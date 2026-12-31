#!/usr/bin/env python3
"""Unit tests for unified demiArch bar, tray and corner panels.

Covers:
- Anchor normalization and reuse (including bottom-center -> south for the local assistant)
- Shared Hyprland blur rule (bar-corner-panel without no_blur, bar-popup-hidden tag rule,
  bar-panel-layer-blur covering demiarch-tray-menu, translucent alpha(..., 0.88) CSS)
- Close rules (Escape, focus-out, click-outside, pointer-leave with INFERIOR & hold_open guards)
- Direct switching between panels via the shared bar-panel pidfile
- Fractional-scale geometry matrix at scales 1.0, 1.25, 1.5, 2.0 on 3840x2160 and 1920x1080
- 4K @ 1.5 scale PopupOpacityAnimation slow-first-frame clamp and _placement_confirmed tolerance
"""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
HYPR_DIR = TESTS_DIR.parent / "desktops" / "shared" / "hypr"
sys.path.insert(0, str(HYPR_DIR))

_tmp = tempfile.mkdtemp(prefix="demiarch-unified-panels-")
os.environ["XDG_CONFIG_HOME"] = _tmp
os.environ["XDG_RUNTIME_DIR"] = _tmp

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk
    import demiarch_gtk as dg
    HAS_GTK = Gtk.init_check([])[0]
except Exception:
    HAS_GTK = False
    dg = None


def pump(ms=30):
    if not HAS_GTK:
        return
    end = GLib.get_monotonic_time() + ms * 1000
    while GLib.get_monotonic_time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)


class SharedBlurRuleTests(unittest.TestCase):
    def setUp(self):
        self.rules = (HYPR_DIR / "rules.lua").read_text(encoding="utf-8")

    def _block(self, name):
        start = self.rules.index(f'name = "{name}"')
        return self.rules[start:self.rules.index("})", start)]

    def test_single_shared_window_rule_covers_all_panel_anchors_and_enables_blur(self):
        block = self._block("bar-corner-panel")
        m = re.search(r'class\s*=\s*"([^"]+)"', block)
        self.assertIsNotNone(m)
        pattern = m.group(1)
        for cls in (
            "org.demiarch.panel",
            "org.demiarch.panel.southeast",
            "org.demiarch.panel.southwest",
            "org.demiarch.panel.northeast",
            "org.demiarch.panel.northwest",
            "org.demiarch.panel.south",
            "org.demiarch.panel.north",
            "org.demiarch.panel.east",
            "org.demiarch.panel.west",
            "org.demiarch.panel.calendar",
        ):
            self.assertRegex(cls, pattern, cls)
        self.assertNotIn("no_blur = true", block)
        self.assertNotIn("move = {", block)
        self.assertIn("float = true", block)
        self.assertIn("pin = true", block)

    def test_hidden_tag_rule_suppresses_blur_only_before_reveal(self):
        block = self._block("bar-popup-hidden")
        self.assertIn('tag = "demiarch-popup-hidden"', block)
        self.assertIn("no_blur = true", block)
        # The compositor must not override opacity: GTK opacity alone drives visibility
        # and the open fade, so the reveal is not held back by the hidden tag.
        self.assertNotIn("opacity", block)

    def test_shared_layer_blur_covers_tray_menu(self):
        block = self._block("bar-panel-layer-blur")
        m = re.search(r'namespace\s*=\s*"([^"]+)"', block)
        self.assertIsNotNone(m)
        self.assertRegex("demiarch-tray-menu", m.group(1))
        self.assertIn("blur = true", block)
        self.assertIn("ignore_alpha = 0.3", block)

    def test_panel_surfaces_are_translucent_so_blur_is_visible(self):
        for fname, needle in (
            ("demiarch_gtk.py", "background-color: alpha({surface}, 0.88);"),
            ("demiarch-updater.py", "background-color: alpha({surface}, 0.88);"),
            ("demiarch_menu.py", "background-color: alpha({surface}, 0.88);"),
            ("app-launcher.py", "background-color: alpha({palette['surface']}, 0.88);"),
            ("demiarch-bar.py", "background-color: alpha(@container, 0.88);"),
        ):
            src = (HYPR_DIR / fname).read_text(encoding="utf-8")
            self.assertIn(needle, src, fname)


@unittest.skipUnless(HAS_GTK, "GTK display not available")
class ScaleGeometryMatrixTests(unittest.TestCase):
    """Verify logical placement & clamping at scales 1.0, 1.25, 1.5, 2.0 on 4K and 1080p."""

    RESOLUTIONS = ((3840, 2160), (1920, 1080))
    SCALES = (1.0, 1.25, 1.5, 2.0)
    ANCHORS = (
        "southeast", "southwest", "northeast", "northwest",
        "south", "bottom-center", "north", "calendar", "center",
    )

    def test_geometry_matrix_4k_and_1080p_all_scales(self):
        bar_h = 44
        panel_w, panel_h = 440, 520
        for pw, ph in self.RESOLUTIONS:
            for scale in self.SCALES:
                mon = {
                    "id": 0, "name": "DP-1", "x": 0, "y": 0,
                    "width": pw, "height": ph, "scale": scale, "transform": 0,
                    "reserved": [0, bar_h, 0, bar_h], "focused": True, "disabled": False,
                }
                exp_mw = int(round(pw / scale))
                exp_mh = int(round(ph / scale))
                exp_wh = exp_mh - 2 * bar_h
                for anchor in self.ANCHORS:
                    g = dg.compute_panel_geometry(anchor, panel_w, panel_h, mon)
                    self.assertEqual(g["monitor_rect"], (0, 0, exp_mw, exp_mh))
                    self.assertEqual(g["work_area"], (0, bar_h, exp_mw, exp_wh))
                    w, h = g["size"]
                    tx, ty = g["target"]
                    self.assertLessEqual(w, exp_mw)
                    self.assertLessEqual(h, exp_wh)
                    self.assertGreaterEqual(tx, 0)
                    self.assertGreaterEqual(ty, bar_h)
                    self.assertLessEqual(tx + w, exp_mw)
                    self.assertLessEqual(ty + h, bar_h + exp_wh)
                    if anchor in ("south", "bottom-center"):
                        self.assertEqual(g["anchor"], "south")
                        self.assertEqual(tx, (exp_mw - w) // 2)
                        self.assertEqual(ty, max(bar_h, bar_h + exp_wh - h - dg.PANEL_CORNER_GAP))
                    elif anchor == "calendar":
                        self.assertEqual(tx, (exp_mw - w) // 2)
                        self.assertEqual(ty, bar_h + min(dg.PANEL_CORNER_GAP, exp_wh - h))
                    elif anchor == "center":
                        self.assertEqual(tx, (exp_mw - w) // 2)
                        self.assertEqual(ty, bar_h + (exp_wh - h) // 2)

    def test_bottom_center_alias_and_class_for_assistant_reuse(self):
        self.assertEqual(dg.normalize_panel_anchor("bottom-center"), "south")
        self.assertEqual(dg.normalize_panel_anchor("bottom_center"), "south")
        self.assertEqual(dg.panel_window_class("bottom-center"), "org.demiarch.panel.south")
        win = dg.CornerPanelWindow(
            "Assistant", width=460, height=520,
            anchor="bottom-center", app_id="assistant", close_on_leave=False,
        )
        self.assertEqual(win.anchor, "south")
        self.assertEqual(win.window_class, "org.demiarch.panel.south")
        self.assertFalse(win.close_on_leave)
        win.destroy()
        pump()

    def test_fractional_scale_placement_confirmed_tolerance_4k_1_5(self):
        mon = {
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 3840, "height": 2160, "scale": 1.5, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        self.assertEqual(dg.scale_placement_tolerance(mon), 3)
        win = dg.CornerPanelWindow("Sound", width=440, height=300, anchor="southeast", app_id="sound")
        tx, ty = dg.compute_popup_position("southeast", 446, 300, mon)
        # Simulate Hyprland 1.5x fractional rounding shifting reported at/size by 3 logical px.
        # The expected southeast position depends on the reported size as well.
        rx, ry = dg.compute_popup_position("southeast", 443, 297, mon)
        client = {
            "address": "0x15", "class": win.window_class, "pid": os.getpid(),
            "mapped": True, "at": [rx - 3, ry - 3], "size": [443, 297],
        }
        placer = dg.FloatingPopupPlacer(
            win, "southeast", win.window_class,
            hypr_query=lambda args, timeout=1.0: [client] if args == ["clients"] else [mon],
        )
        placer._fitted_size = (446, 300)
        placer._content_ready = True
        self.assertTrue(placer._placement_confirmed())
        client["at"] = [rx - 4, ry - 4]
        self.assertFalse(placer._placement_confirmed())
        placer.stop()
        win.destroy()
        pump()


@unittest.skipUnless(HAS_GTK, "GTK display not available")
class SharedCloseAndSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dg.init()

    def test_pointer_leave_close_rules_and_guards(self):
        win = dg.CornerPanelWindow("Sound", width=360, height=240, anchor="southeast", app_id="sound")
        win._placer.schedule = lambda initial=False: None
        win.show_all()
        pump(30)
        win._placement_guard_until = 0.0

        closed = []
        win.close = lambda: closed.append(True)

        class Ev:
            def __init__(self, detail):
                self.detail = detail

        # Leaving before ever entering must NOT close (cursor starts on bar button).
        win._on_pointer_leave(win, Ev(Gdk.NotifyType.NONLINEAR))
        self.assertIsNone(win._leave_close_source)

        # Enter, then child crossing (INFERIOR) must NOT close.
        win._on_pointer_enter(win, Ev(Gdk.NotifyType.NONLINEAR))
        win._on_pointer_leave(win, Ev(Gdk.NotifyType.INFERIOR))
        self.assertTrue(win._pointer_inside)
        self.assertIsNone(win._leave_close_source)

        # hold_open blocks pointer-leave close.
        win.set_hold_open(True)
        win._on_pointer_leave(win, Ev(Gdk.NotifyType.NONLINEAR))
        self.assertIsNone(win._leave_close_source)
        win.set_hold_open(False)

        # Real leave after enter schedules close; executing callback closes window.
        win._on_pointer_enter(win, Ev(Gdk.NotifyType.NONLINEAR))
        win._on_pointer_leave(win, Ev(Gdk.NotifyType.NONLINEAR))
        self.assertIsNotNone(win._leave_close_source)
        win._cancel_leave_close()
        win._close_if_pointer_left()
        self.assertEqual(closed, [True])

        win.destroy()
        pump()

    def setUp(self):
        runtime = tempfile.TemporaryDirectory(prefix="demiarch-panel-runtime-")
        self.addCleanup(runtime.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime.name})
        env.start()
        self.addCleanup(env.stop)

    def test_direct_switching_between_panels_via_shared_pidfile(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        try:
            self.assertEqual(dg.claim_bar_panel("sound", pid=proc.pid), "open")
            self.assertEqual(dg.claim_bar_panel("calendar", pid=os.getpid()), "open")
            proc.wait(timeout=2)
            self.assertIsNotNone(proc.returncode)
            self.assertTrue(dg.is_panel_owner("calendar"))
            dg.clear_panel_pid("calendar")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    def _read_pidfile(self):
        try:
            return Path(dg.panel_pidfile()).read_text(encoding="utf-8").split()
        except OSError:
            return []

    def _wait_for(self, predicate, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return True
            time.sleep(0.02)
        return predicate()

    def test_opening_another_panel_closes_resident_anchored_menu_and_launcher(self):
        # Anchored menus and the anchored launcher are resident daemons: they must be
        # closable through the shared pidfile without the daemon itself being signalled.
        runtime = os.environ["XDG_RUNTIME_DIR"]
        for app_id, script, dismiss_args in (
            ("power", "demiarch_menu.py", ["close"]),
            ("launcher", "app-launcher.py", ["--send", "dismiss"]),
        ):
            with self.subTest(panel=app_id):
                marker = Path(runtime) / f"dismissed-{app_id}"
                marker.unlink(missing_ok=True)
                daemon = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
                try:
                    dismiss = [
                        sys.executable, "-c",
                        "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text('1')", str(marker),
                    ]
                    proxy = dg.register_resident_bar_panel(app_id, dismiss)
                    self.assertIsNotNone(proxy)
                    self.assertNotEqual(proxy, os.getpid())
                    self.assertEqual(self._read_pidfile(), [app_id, str(proxy), dg.current_panel_token()])
                    self.assertEqual(len(self._read_pidfile()), 3)
                    # Same panel re-placing keeps the same proxy.
                    self.assertEqual(dg.register_resident_bar_panel(app_id, dismiss), proxy)

                    # Another bar panel opens through the shared claim path.
                    self.assertEqual(dg.claim_bar_panel("sound", pid=os.getpid()), "open")
                    self.assertTrue(self._wait_for(marker.exists), f"{script} was not dismissed")
                    self.assertIsNone(daemon.poll(), "resident daemon must stay alive")
                    self.assertTrue(dg.is_panel_owner("sound"))

                    # The dismissed panel's own cleanup must not clear the new owner's claim.
                    dg.release_resident_bar_panel()
                    self.assertTrue(dg.is_panel_owner("sound"))
                    dg.clear_panel_pid("sound")
                finally:
                    dg.release_resident_bar_panel()
                    daemon.kill()
                    daemon.wait(timeout=2)

    def test_resident_panel_release_clears_its_own_pidfile_entry(self):
        dismiss = [sys.executable, "-c", "pass"]
        proxy = dg.register_resident_bar_panel("settings", dismiss)
        self.assertEqual(self._read_pidfile(), ["settings", str(proxy), dg.resident_bar_panel_token()])
        self.assertEqual(len(self._read_pidfile()), 3)
        dg.release_resident_bar_panel()
        self.assertEqual(self._read_pidfile(), [])
        self.assertFalse(dg._panel_pid_alive(proxy))

    def test_anchored_menu_and_launcher_register_and_release_shared_panel(self):
        menu = (HYPR_DIR / "demiarch_menu.py").read_text(encoding="utf-8")
        launcher = (HYPR_DIR / "app-launcher.py").read_text(encoding="utf-8")
        self.assertIn("register_resident_bar_panel(self.menu_id or \"menu\"", menu)
        self.assertIn("release_resident_bar_panel()", menu)
        self.assertIn('register_resident_bar_panel("launcher"', launcher)
        self.assertIn('release_resident_bar_panel("launcher")', launcher)
        self.assertIn('"--send", "dismiss"', launcher)

    def test_popup_opacity_animation_slow_first_frame_does_not_skip_fade(self):
        # New design: progress follows the real clock from the fade start. A slow first
        # paint lands part-way along the curve instead of restarting it (which stretched
        # opens), and a first paint later than the duration finishes the fade at once.
        values = []

        class DummyTarget:
            def set_opacity(self, v):
                values.append(float(v))

        anim = dg.PopupOpacityAnimation([DummyTarget()])
        anim.start(0.0, 1.0, 140)
        anim._started_at = time.monotonic() - 0.07
        keep_going = anim._tick()
        self.assertTrue(keep_going)
        self.assertGreater(anim.value, 0.5)
        self.assertLess(anim.value, 1.0)
        started = anim._started_at
        anim._started_at = time.monotonic() - 0.25
        self.assertNotEqual(started, anim._started_at)
        keep_going = anim._tick()
        self.assertFalse(keep_going)
        self.assertEqual(anim.value, 1.0)
        self.assertFalse(anim.running)
        anim.stop()

    def test_popup_fade_uses_frame_clock_when_widget_is_realized(self):
        if not HAS_GTK:
            self.skipTest("GTK display unavailable")
        win = Gtk.Window()
        win.realize()
        try:
            anim = dg.PopupOpacityAnimation([win])
            anim.start(0.0, 1.0, dg.POPUP_OPEN_ANIM_MS)
            self.assertEqual(anim.driver, "frame-clock")
            self.assertIsNotNone(anim._tick_id)
            self.assertIsNone(anim._source)
            anim.stop()
            self.assertIsNone(anim._tick_id)
        finally:
            win.destroy()
        # Headless targets without a frame clock fall back to the timer.
        class DummyTarget:
            def set_opacity(self, v):
                pass
        anim = dg.PopupOpacityAnimation([DummyTarget()])
        anim.start(0.0, 1.0, 140)
        self.assertEqual(anim.driver, "timer")
        anim.stop()

    def test_reveal_drops_hidden_tag_without_blocking_the_fade(self):
        src = (HYPR_DIR / "demiarch_gtk.py").read_text(encoding="utf-8")
        reveal = src[src.index("    def _reveal_window(self, force=False):"):]
        reveal = reveal[:reveal.index("\n    def ", 10)]
        self.assertIn("threading.Thread(", reveal)
        self.assertIn("_client_address", reveal)
        self.assertLess(reveal.index("tag = '-demiarch-popup-hidden'"),
                        reveal.index("start_popup_open_animation(self.window)"))

    def test_calendar_and_corner_panels_share_the_8px_gap(self):
        spec = __import__("importlib.util", fromlist=["util"])
        loader = spec.spec_from_file_location("calendar_panel_gap", HYPR_DIR / "calendar-panel.py")
        cal = spec.module_from_spec(loader)
        loader.loader.exec_module(cal)
        self.assertEqual(dg.PANEL_CORNER_GAP, 8)
        self.assertEqual(cal.PANEL_GAP, dg.PANEL_CORNER_GAP)
        mon = {"id": 0, "name": "DP-1", "x": 0, "y": 0, "width": 3840, "height": 2160,
               "scale": 1.5, "transform": 0, "reserved": [0, 0, 0, 0]}
        _, (wx, wy, ww, wh) = dg.monitor_logical_rect(mon)
        _cx, cy = dg.compute_popup_position("calendar", 308, 280, mon)
        self.assertEqual(cy, wy + 8)
        _sx, sy = dg.compute_popup_position("southeast", 420, 500, mon)
        self.assertEqual(sy + 500, wy + wh - 8)

    def test_every_panel_pointer_leave_handler_runs_without_name_error(self):
        if not HAS_GTK:
            self.skipTest("GTK display unavailable")
        import importlib.util
        import types

        def load(name, filename):
            spec = importlib.util.spec_from_file_location(name, HYPR_DIR / filename)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        event = types.SimpleNamespace(detail=None)
        future = time.monotonic() + 60.0
        checked = []

        cal_mod = load("calendar_panel_leave", "calendar-panel.py")
        cal = types.SimpleNamespace(Gdk=Gdk, _pointer_entered=True, _placement_guard_until=future)
        cal_mod.CalendarPanel._on_pointer_leave(cal, None, event)
        cal_mod.CalendarPanel._close_if_pointer_left(
            types.SimpleNamespace(_pointer_inside=True, _placement_guard_until=future))
        checked.append("calendar")

        upd = load("updater_leave", "demiarch-updater.py")
        u = types.SimpleNamespace(Gdk=Gdk, anchor="southwest", _pointer_entered=True,
                                  hold_open=False, state="idle", auth_active=False,
                                  _placement_guard_until=future)
        upd.UpdaterWindow._on_pointer_leave(u, None, event)
        upd.UpdaterWindow._close_if_pointer_left(
            types.SimpleNamespace(anchor="southwest", _pointer_inside=True, hold_open=False,
                                  state="idle", auth_active=False,
                                  _placement_guard_until=future))
        checked.append("updater")

        menu_mod = load("menu_leave", "demiarch_menu.py")
        menu_cls = menu_mod._ensure_gtk().get("MenuWindow")
        self.assertIsNotNone(menu_cls, "menu window class not found")
        menu_cls._on_pointer_leave(
            types.SimpleNamespace(_pointer_entered=True, _placement_guard_until=future), None, event)
        checked.append("menu")

        launcher = load("launcher_leave", "app-launcher.py")
        lwin = launcher.create_launcher_window(anchor="southwest", apps=[], daemon_mode=True)
        try:
            lwin._pointer_entered = True
            lwin._open = True
            lwin._placement_guard_until = future
            lwin._on_pointer_leave(None, event)
            lwin._close_if_pointer_left()
        finally:
            lwin.destroy()
        checked.append("launcher")

        corner = dg.CornerPanelWindow("Sound", anchor="southeast", app_id="sound")
        try:
            corner._pointer_entered = True
            corner._placement_guard_until = future
            corner._on_pointer_leave(None, event)
            corner._close_if_pointer_left()
        finally:
            corner.destroy()
        checked.append("corner")
        self.assertEqual(checked, ["calendar", "updater", "menu", "launcher", "corner"])


@unittest.skipUnless(dg is not None, "demiarch_gtk unavailable")
class AllPanelSwitchTests(unittest.TestCase):
    # (panel id, launch path). All bar menus share one resident daemon.
    PANELS = (
        ("tray-menu", "tray"), ("launcher", "launcher"), ("settings", "menu"),
        ("power", "menu"), ("sound", "shell"), ("titlebars", "menu"),
        ("windows", "menu"), ("updates", "menu"), ("notifications", "menu"),
        ("calendar", "direct"), ("bluetooth", "shell"), ("network-manager", "shell"),
        ("displays", "standalone"), ("updater", "shell"),
    )

    def test_every_panel_switch_keeps_only_new_panel_after_late_close(self):
        import ast
        import contextlib
        import importlib.util
        import io
        import itertools
        import json
        import signal
        import types

        def load(filename):
            spec = importlib.util.spec_from_file_location(
                "switch_" + re.sub(r"\W", "_", filename), HYPR_DIR / filename)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        menu, launcher, bar = load("demiarch_menu.py"), load("app-launcher.py"), load("demiarch-bar.py")
        trees = {}

        def function(mod, name, scope, parent=None):
            tree = trees.setdefault(mod.__file__, ast.parse(Path(mod.__file__).read_text(encoding="utf-8")))
            base = tree
            if parent:
                base = next(n for n in ast.walk(tree)
                            if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == parent)
            fn = next(n for n in ast.walk(base) if isinstance(n, ast.FunctionDef) and n.name == name)
            ns = dict(mod.__dict__)
            ns.update(scope)
            exec(compile(ast.Module(body=[fn], type_ignores=[]), mod.__file__, "exec"), ns)
            return ns[name]

        real_popen = subprocess.Popen
        real_getpid = os.getpid()
        kinds = dict(self.PANELS)
        shell_script = r"""
source "$1"
kill() {
  if [[ "$1" == -0 ]]; then
    [[ -e "$FAKE_PANEL_DIR/$2.alive" ]]
    return
  fi
  printf '%s\n' "$1" >> "$FAKE_PANEL_DIR/signals"
  rm -f "$FAKE_PANEL_DIR/$1.alive"
}
bar_panel_prepare "$2" --anchor southeast
printf '%s\n' "$$"
"""
        with tempfile.TemporaryDirectory(prefix="demiarch-switch-") as runtime, \
                contextlib.ExitStack() as stack:
            root = Path(runtime)
            fake = root / "fake"
            fake.mkdir()
            stack.enter_context(mock.patch.dict(os.environ, {
                "XDG_RUNTIME_DIR": runtime, "FAKE_PANEL_DIR": str(fake)}))
            os.environ.pop("DEMIARCH_PANEL_TOKEN", None)
            os.environ.pop("DEMIARCH_BAR_PANEL_CLAIMED", None)

            ctx = {"pid": real_getpid}
            residents, processes = {}, {}
            instances, pending = [], []
            ids = itertools.count(900000)
            menu_current = {"win": None, "conn": None, "spec": None}
            active_file = root / "active.json"

            @contextlib.contextmanager
            def run_as(inst):
                group = inst.kind if inst.kind in ("menu", "launcher", "tray") else id(inst)
                previous = ctx["pid"], dg._resident_panel
                ctx["pid"] = inst.pid
                dg._resident_panel = residents.setdefault(
                    group, {"proc": None, "app_id": None, "token": None})
                try:
                    yield
                finally:
                    ctx["pid"], dg._resident_panel = previous

            def mark_dead(pid):
                processes[pid].alive = False
                (fake / f"{pid}.alive").unlink(missing_ok=True)

            def add_proc(pid, inst=None):
                processes[pid] = types.SimpleNamespace(pid=pid, alive=True, inst=inst, proxy=None)
                (fake / f"{pid}.alive").touch()
                return processes[pid]

            class FakeProxy:
                def __init__(self, argv):
                    self.pid = next(ids)
                    add_proc(self.pid).proxy = self
                    self.argv = list(argv)
                    self.stdin = types.SimpleNamespace(close=self.kill)

                def poll(self):
                    return None if processes[self.pid].alive else 0

                def wait(self, timeout=None):
                    return 0

                def kill(self):
                    mark_dead(self.pid)

            def fake_popen(argv, *args, **kwargs):
                if isinstance(argv, (list, tuple)) and len(argv) >= 3 and argv[2] == dg._RESIDENT_PROXY_CODE:
                    return FakeProxy(argv)
                return real_popen(argv, *args, **kwargs)

            def queue_signal(pid):
                p = processes[pid]
                mark_dead(pid)
                if p.proxy is not None:
                    args = p.proxy.argv[4:]
                    pending.append(("resident", p.inst, args[0] if args else None, args[1:]))
                else:
                    pending.append(("process", p.inst, None, None))

            class ProcessOS:
                def __getattr__(self, name):
                    return getattr(os, name)

                @staticmethod
                def getpid():
                    return ctx["pid"]

                @staticmethod
                def kill(pid, sig):
                    pid = int(pid)
                    if pid not in processes:
                        raise AssertionError(f"unexpected signal to pid {pid}")
                    if not processes[pid].alive:
                        raise ProcessLookupError(pid)
                    if sig == signal.SIGTERM:
                        queue_signal(pid)
                    elif sig != 0:
                        raise AssertionError(sig)

            stack.enter_context(mock.patch.object(dg, "os", ProcessOS()))
            stack.enter_context(mock.patch.object(dg.subprocess, "Popen", side_effect=fake_popen))

            def destroy_menu(win):
                destroy(win)

            class MenuWindowDouble:
                def __init__(self, inst):
                    self.inst = inst
                    self.menu_id = inst.name
                    self._panel_class = "panel"
                    self.sort_panel = None
                    self.cancelled = False
                    self._placer = None
                    self._backdrop = None
                    self._finished = True
                    self._cancel_leave_close = lambda: None

                def cancel(self):
                    self.inst.open = False
                    if menu_current["win"] is self:
                        menu_current["win"] = None
                    destroy_menu(self)

            menu_scope = {"dg": dg, "_process_is_menu_daemon": lambda: True}
            register_menu = function(menu, "_register_shared_panel", menu_scope, "MenuWindow")
            destroy = function(menu, "_on_destroy", menu_scope, "MenuWindow")

            def dismiss_menu(_reason="closed"):
                if menu_current["win"] is not None:
                    menu_current["win"].cancel()

            def reply(_conn, payload):
                menu_current["reply"] = payload

            handle_menu = function(menu, "_handle_client", {
                "dg": dg, "current": menu_current, "_reply_and_close": reply,
                "_dismiss_current": dismiss_menu})

            def menu_request(payload, timeout_s=None):
                data = [json.dumps(payload).encode() + b"\n"]
                conn = types.SimpleNamespace(settimeout=lambda _t: None,
                                             recv=lambda _n: data.pop(0) if data else b"")
                menu_current.pop("reply", None)
                handle_menu(conn)
                return menu_current.get("reply")

            def get_active():
                try:
                    return json.loads(active_file.read_text(encoding="utf-8"))
                except OSError:
                    return None

            stack.enter_context(mock.patch.object(menu, "_send_daemon_request", side_effect=menu_request))
            stack.enter_context(mock.patch.object(menu, "get_active_menu", side_effect=get_active))
            stack.enter_context(mock.patch.object(menu, "active_file", return_value=str(active_file)))
            stack.enter_context(mock.patch.object(menu, "lock_file", return_value=str(root / "menu.lock")))

            class LauncherWindowDouble:
                @property
                def is_open(self):
                    return any(i.open for i in instances if i.kind == "launcher")

                def dismiss(self):
                    for i in instances:
                        if i.kind == "launcher":
                            i.open = False
                    dg.release_resident_bar_panel("launcher")

            launcher_obj = object.__new__(launcher.LauncherDaemon)
            launcher_obj.window = LauncherWindowDouble()

            def deliver(event):
                mode, inst, token, args = event
                with run_as(inst):
                    if mode == "process":
                        inst.open = False
                        dg.clear_panel_pid(inst.name)
                    elif mode == "window":
                        if inst.open:
                            inst.window.cancel()
                    elif inst.kind == "menu":
                        self.assertEqual(args[-1:], ["close"])
                        with mock.patch.dict(os.environ, {"DEMIARCH_PANEL_TOKEN": str(token)}), \
                                contextlib.redirect_stdout(io.StringIO()):
                            menu.main(["close"])
                    elif inst.kind == "launcher":
                        self.assertEqual(args[-2:], ["--send", "dismiss"])
                        sent = []
                        with mock.patch.object(launcher, "send_daemon_command",
                                               side_effect=lambda command, *a, **kw: sent.append(command) or ""), \
                                mock.patch.dict(os.environ, {"DEMIARCH_PANEL_TOKEN": str(token)}), \
                                contextlib.redirect_stdout(io.StringIO()):
                            launcher.main(["--send", "dismiss"])
                        self.assertEqual(len(sent), 1)
                        # The daemon does not inherit the proxy client's environment.
                        launcher_obj.handle_command(sent[0])

            Tray = type("TrayDouble", (), {
                name: function(bar, name, {"_import_demiarch_gtk": lambda: dg}, "SniTrayHost")
                for name in ("_panel_record", "close_other_panel_for_tray_menu",
                             "_watch_panel_record", "close_tray_menu")
            })
            daemon_pids = {kind: next(ids) for kind in ("menu", "launcher", "tray")}
            tray = None

            def record():
                try:
                    return Path(dg.panel_pidfile()).read_text(encoding="utf-8").split()
                except FileNotFoundError:
                    return []

            def open_panel(name):
                kind = kinds[name]
                inst = types.SimpleNamespace(name=name, kind=kind, open=False,
                                             pid=daemon_pids.get(kind) or next(ids))
                instances.append(inst)
                if kind not in daemon_pids:
                    add_proc(inst.pid, inst)

                if kind == "shell":
                    # The shell launcher claims the panel, then execs Python under the same pid.
                    result = subprocess.run(
                        ["bash", "-c", shell_script, "bash", str(HYPR_DIR / "bar-panel.sh"), name],
                        capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    signals = fake / "signals"
                    if signals.exists():
                        for line in signals.read_text().split():
                            queue_signal(int(line))
                        signals.unlink()
                    claimed = record()
                    self.assertEqual(len(claimed), 3, claimed)
                    self.assertEqual(claimed[1], result.stdout.strip())
                    Path(dg.panel_pidfile()).write_text(
                        f"{name} {inst.pid} {claimed[2]}\n", encoding="utf-8")

                with run_as(inst):
                    if kind in ("menu", "launcher"):
                        if kind == "menu" and menu_current["win"] is not None:
                            # Delay destruction of the menu replaced inside the same daemon.
                            pending.append(("window", menu_current["win"].inst, None, None))
                            menu_current["win"] = None
                        dg.close_other_bar_panel(name)
                        if kind == "menu":
                            inst.window = MenuWindowDouble(inst)
                            register_menu(inst.window)
                            menu_current["win"] = inst.window
                            menu_current["spec"] = {"menu_id": name}
                            active_file.write_text(json.dumps({
                                "menu_id": name, "pid": inst.pid, "daemon": True}), encoding="utf-8")
                        else:
                            dg.register_resident_bar_panel(
                                "launcher", [sys.executable, str(HYPR_DIR / "app-launcher.py"),
                                             "--send", "dismiss"])
                        processes[dg._resident_panel["proc"].pid].inst = inst
                    elif kind == "tray":
                        tray.close_other_panel_for_tray_menu()
                        tray._active_menu = types.SimpleNamespace(
                            close_submenu=lambda: None,
                            destroy=lambda: setattr(inst, "open", False))
                    elif kind == "standalone":
                        # The Settings Hub closes before launching the full Displays window;
                        # any other popup closes when Displays takes focus.
                        for old in instances:
                            if old is inst or not old.open:
                                continue
                            if old.kind == "tray":
                                tray.close_tray_menu()
                            else:
                                current = record()
                                if current:
                                    queue_signal(int(current[1]))
                                    Path(dg.panel_pidfile()).unlink(missing_ok=True)
                    else:
                        if kind == "direct" or name == "updater":
                            dg.close_other_bar_panel(name)
                        dg.write_panel_pid(name)
                inst.open = True
                tray._watch_panel_record()
                return inst

            checked, failures = [], []
            for (old_name, old_kind), (new_name, new_kind) in itertools.permutations(self.PANELS, 2):
                residents.clear()
                instances.clear()
                pending.clear()
                menu_current.update(win=None, conn=None, spec=None)
                for p in (Path(dg.panel_pidfile()), Path(dg.panel_closed_file()), active_file):
                    p.unlink(missing_ok=True)
                tray = Tray()
                tray._active_menu = tray._pending_menu = tray._active_backdrop = None
                tray._menu_generation = 0
                tray._layout_sub_id = None
                tray.conn = None

                with self.subTest(old=old_name, new=new_name):
                    try:
                        old = open_panel(old_name)
                        self.assertTrue(old.open)
                        open_panel(new_name)
                        if old_kind == "standalone":
                            # Displays is a full settings window; bar popups must not kill it.
                            self.assertTrue(old.open)
                            old.open = False
                        for event in list(pending):
                            deliver(event)
                        tray._watch_panel_record()
                        self.assertEqual([i.name for i in instances if i.open], [new_name])
                        if new_kind in ("tray", "standalone"):
                            self.assertEqual(record(), [])
                        else:
                            self.assertEqual(len(record()), 3, record())
                            self.assertEqual(record()[0], new_name)
                        if new_kind == "menu":
                            self.assertEqual((get_active() or {}).get("menu_id"), new_name)
                        checked.append((old_name, new_name))
                    except Exception as exc:
                        failures.append(f"{old_name} -> {new_name}: {type(exc).__name__}: {exc}")

            self.assertEqual(failures, [], "\n" + "\n".join(failures))
            self.assertEqual(len(checked), len(self.PANELS) * (len(self.PANELS) - 1))


@unittest.skipUnless(HAS_GTK, "GTK display not available")
class BluetoothForgetConfirmationTests(unittest.TestCase):
    def setUp(self):
        import importlib.util

        runtime = tempfile.TemporaryDirectory(prefix="demiarch-bluetooth-confirm-")
        self.addCleanup(runtime.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime.name})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("bluetooth_confirm", HYPR_DIR / "bluetooth.py")
        self.bt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bt)
        self.device = {"address": "00:11:22:33:44:55", "name": "Test headphones",
                       "paired": True, "connected": False, "trusted": True}
        self.state = {"available": True, "error": None,
                      "adapter": {"powered": True, "name": "Adapter", "address": "00:00:00:00:00:00"},
                      "devices": [self.device]}
        self.removed = []

        def remove(address):
            self.removed.append(address)
            self.state = dict(self.state, devices=[])
            return {"ok": True}

        for name, value in (
            ("remove_device", mock.Mock(side_effect=remove)),
            ("collect_state", mock.Mock(side_effect=lambda **_kw: self.state)),
            ("stop_active_ctl", mock.Mock()),
        ):
            patcher = mock.patch.object(self.bt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        dg.init()
        with mock.patch.object(self.bt.BluetoothWindow, "refresh"):
            self.app = self.bt.BluetoothWindow(dg, Gtk, GLib, anchor="southeast")
        self.win = self.app.win
        self.destroyed = False
        self.win.connect("destroy", lambda *_: setattr(self, "destroyed", True))

        def cleanup():
            if not self.destroyed:
                self.win.destroy()
            pump()
        self.addCleanup(cleanup)
        self.app.state = self.state
        self.app.render(self.state)
        self.app._run_async = lambda _status, work, done: done(work())
        self.win.show_all()
        pump()

    def buttons(self, label):
        found = []

        def walk(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label() == label:
                found.append(widget)
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(self.app.body)
        return found

    def click(self, label):
        found = self.buttons(label)
        self.assertEqual(len(found), 1, label)
        found[0].clicked()
        pump()

    def test_cancel_does_not_remove_device(self):
        self.click("Forget")
        self.assertEqual(self.removed, [])
        self.assertTrue(self.win.hold_open)
        self.click("Cancel")
        self.assertEqual(self.removed, [])
        self.assertFalse(self.win.hold_open)
        self.assertEqual(self.buttons("Confirm"), [])

    def test_confirm_removes_device(self):
        self.click("Forget")
        self.assertEqual(self.removed, [])
        self.click("Confirm")
        self.assertEqual(self.removed, [self.device["address"]])
        self.assertFalse(self.win.hold_open)
        self.assertEqual(self.buttons("Confirm"), [])

    def test_pointer_leave_does_not_close_during_confirmation(self):
        import types

        event = types.SimpleNamespace(detail=None)
        self.win._pointer_entered = True
        self.win._placement_guard_until = 0
        # A close already scheduled before confirmation must also be cancelled.
        self.win._on_pointer_leave(self.win, event)
        self.click("Forget")
        self.assertTrue(self.win.hold_open)
        self.win._on_pointer_leave(self.win, event)
        self.assertIsNone(self.win._leave_close_source)
        self.win._on_focus_out(self.win)
        pump(getattr(dg, "PANEL_LEAVE_CLOSE_MS", 350) + 150)
        self.assertFalse(self.destroyed)
        self.assertTrue(self.win.get_visible())
        self.assertEqual(len(self.buttons("Confirm")), 1)
        self.assertEqual(self.removed, [])

        self.click("Cancel")
        self.win._pointer_entered = True
        self.win._placement_guard_until = 0
        self.win._on_pointer_leave(self.win, event)
        self.assertIsNotNone(self.win._leave_close_source)



@unittest.skipUnless(HAS_GTK, "GTK display not available")
class RealMenuDaemonSwitchTests(unittest.TestCase):
    """Drive the real resident demiarch_menu.py daemon for all 5 previously failing pairs."""

    PAIRS = (
        ("power", "Power", "northeast", "settings", "Settings", "northwest"),
        ("settings", "Settings", "northwest", "power", "Power", "northeast"),
        ("titlebars", "Title bars", "northwest", "windows", "Windows", "northwest"),
        ("windows", "Windows", "northwest", "updates", "Updates", "southeast"),
        ("updates", "Updates", "southeast", "notifications", "Notifications", "northwest"),
    )

    def test_real_daemon_menu_to_menu_switches_keep_target_open(self):
        import json
        menu_py = str(HYPR_DIR / "demiarch_menu.py")
        with tempfile.TemporaryDirectory(prefix="demiarch-real-switch-") as tmp:
            env = os.environ.copy()
            env["XDG_RUNTIME_DIR"] = tmp
            env["XDG_CONFIG_HOME"] = tmp
            env["XDG_STATE_HOME"] = tmp
            env["DEMIARCH_MENU_NO_FOCUS_CLOSE"] = "1"
            env["PYTHONPATH"] = str(HYPR_DIR)

            daemon = subprocess.Popen(
                [sys.executable, menu_py, "daemon"],
                env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            self.addCleanup(lambda: (daemon.terminate(), daemon.wait(timeout=3)))
            # Wait for daemon socket to come up.
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = subprocess.run(
                    [sys.executable, menu_py, "status", "--json"],
                    env=env, capture_output=True, text=True, timeout=2,
                )
                if st.returncode == 0 and json.loads(st.stdout).get("daemon_running"):
                    break
                time.sleep(0.05)

            for s_id, s_title, s_anc, t_id, t_title, t_anc in self.PAIRS:
                with self.subTest(source=s_id, target=t_id):
                    p1 = subprocess.Popen(
                        [
                            sys.executable, menu_py, "run",
                            "--menu-id", s_id, "--title", s_title,
                            "--anchor", s_anc, "--stdin-format", "json",
                        ],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, env=env,
                    )
                    p1.stdin.write(json.dumps([{"id": "a", "label": "Item A"}]) + "\n")
                    p1.stdin.close()
                    # Wait until source menu is active.
                    t_open = time.monotonic() + 3.0
                    while time.monotonic() < t_open:
                        st = json.loads(subprocess.check_output(
                            [sys.executable, menu_py, "status", "--json"],
                            env=env, text=True, timeout=2,
                        ))
                        if st.get("open") and (st.get("active") or {}).get("menu_id") == s_id:
                            break
                        time.sleep(0.03)
                    self.assertTrue(st.get("open"), f"{s_id} did not open: {st}")

                    t_sw = time.monotonic()
                    p2 = subprocess.Popen(
                        [
                            sys.executable, menu_py, "run",
                            "--menu-id", t_id, "--title", t_title,
                            "--anchor", t_anc, "--stdin-format", "json",
                        ],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, env=env,
                    )
                    p2.stdin.write(json.dumps([{"id": "b", "label": "Item B"}]) + "\n")
                    p2.stdin.close()

                    # First client must exit cleanly (outcome=replaced -> rc=1), never SIGTERM (-15)
                    # and never hang in a ~750ms proxy deadlock.
                    p1.wait(timeout=3)
                    sw_ms = (time.monotonic() - t_sw) * 1000.0
                    self.assertEqual(p1.returncode, 1, f"{s_id}->{t_id}: p1 rc={p1.returncode}")
                    self.assertLess(sw_ms, 600.0, f"{s_id}->{t_id}: slow switch {sw_ms:.1f}ms")

                    # Give any late close events time to arrive; target must stay open.
                    time.sleep(0.25)
                    self.assertIsNone(p2.poll(), f"{s_id}->{t_id}: target exited early with {p2.poll()}")
                    st2 = json.loads(subprocess.check_output(
                        [sys.executable, menu_py, "status", "--json"],
                        env=env, text=True, timeout=2,
                    ))
                    self.assertTrue(st2.get("open"), f"{s_id}->{t_id}: target closed: {st2}")
                    self.assertEqual((st2.get("active") or {}).get("menu_id"), t_id, st2)

                    subprocess.run(
                        [sys.executable, menu_py, "close"],
                        env=env, check=True, stdout=subprocess.DEVNULL, timeout=3,
                    )
                    p2.wait(timeout=3)


class LauncherFloatingBackdropTests(unittest.TestCase):
    """Anchored launcher uses floating=True backdrop so Layer.TOP blur never covers it."""

    def test_launcher_uses_floating_backdrop_when_anchored(self):
        src = (HYPR_DIR / "app-launcher.py").read_text(encoding="utf-8")
        # Both present_at and show_all must pass floating=True when self._placer is present.
        self.assertGreaterEqual(src.count("floating=True, placer=placer, owner=self"), 2)
        self.assertIn("placer.add_reveal_callback(self._backdrop.reveal)", src)


@unittest.skipUnless(dg is not None, "demiarch_gtk unavailable")
class NotificationCenterCloseTests(unittest.TestCase):
    """Opening an anchored panel closes the swaync notification center only if it is showing (#694)."""

    def setUp(self):
        import contextlib
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory(prefix="demiarch-notif-"))
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": tmp, "HYPRLAND_INSTANCE_SIGNATURE": "test-ipc"}))
        self.client = "/mock/bin/swaync-client"
        self.which = self.stack.enter_context(
            mock.patch.object(dg.shutil, "which", return_value=self.client))
        self.layers = {"DP-1": {"levels": {"2": [
            {"namespace": "demiarch-bar"},
            {"namespace": "swaync-notification-window"},
        ]}}}
        self.ipc_threads = []

        def ipc(command, timeout=1.0):
            import json
            import threading
            self.ipc_threads.append(threading.current_thread())
            if command == "j/layers":
                return json.dumps(self.layers)
            return None

        self.ipc = self.stack.enter_context(
            mock.patch.object(dg, "_hyprland_socket_request", side_effect=ipc))
        self.run = self.stack.enter_context(mock.patch.object(dg.subprocess, "run"))

    def show_notifications(self):
        self.layers["DP-1"]["levels"]["2"].append({"namespace": "swaync-control-center"})

    def finish(self, thread):
        self.assertIsNotNone(thread)
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())

    def test_showing_notification_center_is_closed_in_background(self):
        import threading
        self.show_notifications()
        self.finish(dg.close_notification_center())
        self.ipc.assert_called_once_with("j/layers", timeout=0.5)
        self.assertIsNot(self.ipc_threads[0], threading.main_thread())
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], [self.client, "-cp"])
        self.assertLessEqual(self.run.call_args.kwargs["timeout"], 1.0)

    def test_hidden_notification_center_makes_no_swaync_call(self):
        self.finish(dg.close_notification_center())
        self.ipc.assert_called_once_with("j/layers", timeout=0.5)
        self.run.assert_not_called()
        with mock.patch.object(dg, "hyprctl_json", return_value=None):
            self.finish(dg.close_notification_center())
        self.run.assert_not_called()

    def test_missing_swaync_client_does_nothing(self):
        self.show_notifications()
        self.which.return_value = None
        self.finish(dg.close_notification_center())
        self.ipc.assert_not_called()
        self.run.assert_not_called()
        # The client can also disappear between the lookup and the call.
        self.which.return_value = self.client
        self.run.side_effect = FileNotFoundError("swaync-client")
        self.finish(dg.close_notification_center())

    def test_swaync_timeout_is_ignored(self):
        self.show_notifications()
        errors = []
        self.run.side_effect = subprocess.TimeoutExpired(["swaync-client", "-cp"], 1.0)
        with mock.patch.object(dg.threading, "excepthook", side_effect=lambda args: errors.append(args)):
            self.finish(dg.close_notification_center())
        self.assertEqual(errors, [])
        self.run.assert_called_once()

    def test_anchored_panel_placer_closes_notification_center(self):
        self.show_notifications()
        window = mock.MagicMock()
        window._cancelled = False
        with mock.patch.object(dg.FloatingPopupPlacer, "_register_compositor_placement"), \
                mock.patch.object(dg.FloatingPopupPlacer, "_capture_launch_cursor"), \
                mock.patch.object(dg, "GLib"), \
                mock.patch.object(dg, "prefetch_popup_animation", create=True):
            with mock.patch.object(dg, "close_notification_center",
                                   wraps=dg.close_notification_center) as close:
                dg.FloatingPopupPlacer(window, "northeast", "org.demiarch.panel.northeast")
                close.assert_called_once_with()
            # Wait for the background worker before restoring the mocks.
            import threading
            for th in threading.enumerate():
                if th.name == "close-notification-center":
                    th.join(timeout=3)
            self.run.assert_called_once()
            self.run.reset_mock()
            window._cancelled = True
            with mock.patch.object(dg, "close_notification_center") as close:
                dg.FloatingPopupPlacer(window, "northeast", "org.demiarch.panel.northeast")
                close.assert_not_called()

    def test_tray_menu_closes_notification_center(self):
        src = (HYPR_DIR / "demiarch-bar.py").read_text(encoding="utf-8")
        start = src.index("def close_other_panel_for_tray_menu")
        end = src.index("def _watch_panel_record", start)
        self.assertIn("dg.close_notification_center()", src[start:end])


class HyprlandSocketAndTimingTests(unittest.TestCase):
    """Direct .socket.sock IPC avoids hyprctl subprocesses and DEMIARCH_PANEL_TIMING logs stages."""

    def test_hyprctl_json_and_dispatch_use_socket_ipc_without_subprocess(self):
        import socket as _socket
        import threading as _threading

        with tempfile.TemporaryDirectory(prefix="demiarch-hypr-sock-") as tmp:
            sig = "test_ipc_sig"
            hdir = Path(tmp) / "hypr" / sig
            hdir.mkdir(parents=True)
            sock_path = str(hdir / ".socket.sock")
            srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(8)
            seen = []
            stop = _threading.Event()

            def _serve():
                srv.settimeout(0.1)
                while not stop.is_set():
                    try:
                        conn, _ = srv.accept()
                    except _socket.timeout:
                        continue
                    except OSError:
                        break
                    data = conn.recv(65536).decode("utf-8", "replace")
                    seen.append(data)
                    if data == "j/monitors":
                        conn.sendall(b'[{"name":"DP-1"}]')
                    else:
                        conn.sendall(b"ok")
                    conn.close()

            th = _threading.Thread(target=_serve, daemon=True)
            th.start()
            self.addCleanup(lambda: (stop.set(), srv.close()))

            with mock.patch.dict(os.environ, {
                "XDG_RUNTIME_DIR": tmp,
                "HYPRLAND_INSTANCE_SIGNATURE": sig,
            }):
                with mock.patch.object(dg.subprocess, "run", side_effect=AssertionError("subprocess.run should not be called")):
                    mons = dg.hyprctl_json(["monitors"])
                    self.assertEqual(mons, [{"name": "DP-1"}])
                    self.assertTrue(dg.hyprctl_dispatch("hl.dsp.window.tag({ tag = '-x' })"))
                    self.assertTrue(dg.prepare_corner_placement("northeast", "org.demiarch.panel.northeast"))

            self.assertIn("j/monitors", seen)
            self.assertTrue(any(s.startswith("/dispatch ") for s in seen), seen)
            self.assertTrue(any(s.startswith("/eval ") for s in seen), seen)

    def test_panel_timing_log_writes_monotonic_timestamps_when_env_set(self):
        with tempfile.TemporaryDirectory(prefix="demiarch-timing-") as tmp:
            with mock.patch.dict(os.environ, {
                "XDG_RUNTIME_DIR": tmp,
                "DEMIARCH_PANEL_TIMING": "1",
            }):
                dg.panel_timing_log("power", "window_built", anchor="northeast")
            log_path = Path(tmp) / "demiarch-popup.log"
            self.assertTrue(log_path.exists())
            text = log_path.read_text(encoding="utf-8")
            self.assertIn("[timing]", text)
            self.assertIn("panel='power'", text)
            self.assertIn("stage='window_built'", text)
            self.assertIn("t_mono_ms=", text)


    def test_switch_with_changed_reserved_geometry_computes_fresh_8px_gap(self):
        """Each panel open computes fresh reserved geometry rather than reusing stale bar offsets."""
        mon = {
            "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
            "scale": 1.5, "transform": 0, "focused": True, "reserved": [0, 44, 0, 44],
        }
        client = {
            "address": "0xabc", "class": "org.demiarch.panel.northeast",
            "pid": os.getpid(), "mapped": True, "at": [2292, 57], "size": [260, 269],
        }
        dispatches = []

        def query(args):
            if args == ["clients"]:
                return [dict(client)]
            if args == ["monitors"]:
                return [dict(mon)]
            if args == ["cursorpos"]:
                return {"x": 2400, "y": 20}
            return []

        def dispatch(expr):
            dispatches.append(expr)
            m = re.search(r"x = (-?\d+), y = (-?\d+)", expr)
            if m:
                client["at"] = [int(m.group(1)), int(m.group(2))]
            return True

        placer = dg.FloatingPopupPlacer(
            None, "northeast", "org.demiarch.panel.northeast",
            hypr_query=query, hypr_dispatch=dispatch,
        )
        # First open at reserved=[0, 44, 0, 44] -> y = 44 + 8 = 52.
        placer.place_once()
        self.assertEqual(client["at"], [2292, 52])
        self.assertFalse(placer._user_dragged)

        # Simulate reserved changing (e.g. bar height / exclusive zone changed to 48) on switch.
        mon["reserved"] = [0, 48, 0, 48]
        placer.place_once()
        self.assertEqual(client["at"], [2292, 56])
        self.assertFalse(placer._user_dragged)

        # And back to 44 on next panel open -> fresh geometry gives y = 52.
        mon["reserved"] = [0, 44, 0, 44]
        client["at"] = [2292, 57]
        placer2 = dg.FloatingPopupPlacer(
            None, "northeast", "org.demiarch.panel.northeast",
            hypr_query=query, hypr_dispatch=dispatch,
        )
        placer2.place_once()
        self.assertEqual(client["at"], [2292, 52])

    def test_hyprfocus_5px_slide_does_not_overshoot_and_settle_check_corrects_drift(self):
        """A transient -5px hyprfocus slide must not trigger a +5px overshoot, and post-reveal drift is corrected."""
        mon = {
            "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
            "scale": 1.5, "transform": 0, "focused": True, "reserved": [0, 44, 0, 44],
        }
        # Power at northeast: target is (2292, 52). hyprfocus slides it up to y=47.
        client = {
            "address": "0xdef", "class": "org.demiarch.panel.northeast",
            "pid": os.getpid(), "mapped": True, "at": [2292, 47], "size": [260, 269],
        }
        dispatches = []

        def query(args):
            if args == ["clients"]:
                return [dict(client)]
            if args == ["monitors"]:
                return [dict(mon)]
            if args == ["cursorpos"]:
                return {"x": 2400, "y": 20}
            return []

        def dispatch(expr):
            dispatches.append(expr)
            m = re.search(r"x = (-?\d+), y = (-?\d+)", expr)
            if m:
                client["at"] = [int(m.group(1)), int(m.group(2))]
            return True

        placer = dg.FloatingPopupPlacer(
            None, "northeast", "org.demiarch.panel.northeast",
            hypr_query=query, hypr_dispatch=dispatch,
        )
        placer._compositor_placed = True
        # First poll sees y=47 (ty - 5): must defer, NOT dispatch window.move while mid-slide.
        placer.place_once()
        self.assertEqual(dispatches, [])
        # Once hyprfocus finishes, window is at y=52: already_at_target, still 0 moves.
        client["at"] = [2292, 52]
        placer.place_once()
        self.assertEqual(dispatches, [])
        self.assertTrue(placer._placed_once)

        # If a panel drifts +5px downward post-reveal (y=57 top, or bottom=1393), settle_check fixes it.
        client["at"] = [2292, 57]
        moved = placer.settle_check()
        self.assertTrue(moved)
        self.assertEqual(client["at"], [2292, 52])
        self.assertFalse(placer._user_dragged)

    def test_sound_defer_load_skips_sync_pactl_and_parses_info_defaults(self):
        """SoundWindow(defer_load=True) avoids blocking __init__ on pactl; collect_state reuses info defaults."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("sound_defer_test", HYPR_DIR / "sound.py")
        sound_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sound_mod)
        # 1. _defaults_from_info avoids extra get-default-sink / get-default-source calls.
        calls = []
        def fake_run_pactl(args, pactl=None, timeout=8):
            calls.append(list(args))
            if args == ["info"]:
                return 0, "Default Sink: sink0\nDefault Source: src0\n", ""
            if args[:3] == ["-f", "json", "list"]:
                return 0, "[]", ""
            return 0, "", ""
        with mock.patch.object(sound_mod, "run_pactl", side_effect=fake_run_pactl):
            st = sound_mod.collect_state()
        self.assertTrue(st["available"])
        self.assertEqual(st["default_sink"], "sink0")
        self.assertEqual(st["default_source"], "src0")
        self.assertNotIn(["get-default-sink"], calls)
        self.assertNotIn(["get-default-source"], calls)

        # 2. SoundWindow(..., defer_load=True) must not call collect_state synchronously in __init__.
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            return
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, Gtk
        dg.init()
        with mock.patch.object(sound_mod, "collect_state", side_effect=AssertionError("sync collect_state in __init__")):
            with mock.patch.object(sound_mod.SoundWindow, "refresh_async", return_value=False) as m_async:
                sw = sound_mod.SoundWindow(dg, Gtk, Gdk, anchor="southeast", defer_load=True)
                sw.win.destroy()
        # refresh_async is scheduled via GLib.idle_add, not called synchronously.
        self.assertEqual(m_async.call_count, 0)


    def test_popup_open_animation_duration_is_snappy(self):
        """Open fade duration stays fast so panels reach full visibility without a 140 ms drag."""
        self.assertLessEqual(dg.POPUP_OPEN_ANIM_MS, 60)
        self.assertGreaterEqual(dg.POPUP_OPEN_ANIM_MS, 30)

    def test_hyprfocus_slide_defers_after_size_allocate_both_directions(self):
        """When size-allocate has already set _seen_size, a +/-5px hyprfocus slide still defers."""
        mon = {
            "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
            "scale": 1.5, "transform": 0, "focused": True, "reserved": [0, 44, 0, 44],
        }
        # Bluetooth at southeast: target is (2106, 1058) for 446x330 on 2560x1440 logical.
        for offset in (-5, 5):
            client = {
                "address": "0xbt", "class": "org.demiarch.panel.southeast",
                "pid": os.getpid(), "mapped": True, "at": [2106, 1058 + offset], "size": [446, 330],
            }
            dispatches = []

            def query(args, _client=client):
                if args == ["clients"]:
                    return [dict(_client)]
                if args == ["monitors"]:
                    return [dict(mon)]
                if args == ["cursorpos"]:
                    return {"x": 2400, "y": 1400}
                return []

            def dispatch(expr, _dispatches=dispatches):
                _dispatches.append(expr)
                return True

            placer = dg.FloatingPopupPlacer(
                None, "southeast", "org.demiarch.panel.southeast",
                hypr_query=query, hypr_dispatch=dispatch,
            )
            placer._compositor_placed = True
            placer._seen_size = (446, 330)
            placer.place_once()
            self.assertEqual(dispatches, [], f"offset={offset} should defer instead of moving mid-slide")
            self.assertFalse(placer._placed_once)
            # Once hyprfocus settles at 1058, placement completes with zero moves.
            client["at"] = [2106, 1058]
            placer.place_once()
            self.assertEqual(dispatches, [])
            self.assertTrue(placer._placed_once)

    def test_resident_proxy_wakes_immediately_on_sigterm(self):
        """SIGTERM must wake the resident panel proxy out of select() immediately (not wait 200 ms)."""
        import signal as _signal
        proc = subprocess.Popen(
            [sys.executable, "-c", dg._RESIDENT_PROXY_CODE, "0", "tok-fast", "/bin/true"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(0.06)
            t0 = time.monotonic()
            proc.send_signal(_signal.SIGTERM)
            proc.wait(timeout=2.0)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(elapsed_ms, 120.0, f"proxy SIGTERM exit took {elapsed_ms:.1f} ms")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=1.0)

    def test_resident_proxy_dismiss_does_not_deadlock_switch(self):
        """Switching from a resident menu (e.g. Notifications -> Sound) must not deadlock.

        When bar-panel.sh SIGTERMs the resident proxy while holding the pidfile lock,
        the proxy must detach the dismiss command and exit immediately so bar-panel.sh
        does not burn its 500 ms wait loop while the daemon's release_resident_bar_panel()
        waits for the proxy to exit.
        """
        with tempfile.TemporaryDirectory() as rt:
            env = os.environ.copy()
            env["XDG_RUNTIME_DIR"] = rt
            old_rt = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = rt
            marker = Path(rt) / "dismiss-finished"
            try:
                # Simulate a daemon dismiss command that waits briefly (like a socket
                # round-trip to demiarch_menu.py daemon) before recording its token.
                dismiss = [
                    sys.executable, "-c",
                    "import os, pathlib, sys, time; time.sleep(0.15); "
                    "pathlib.Path(sys.argv[1]).write_text(os.environ.get('DEMIARCH_PANEL_TOKEN', ''))",
                    str(marker),
                ]
                proxy = dg.register_resident_bar_panel("notifications", dismiss)
                self.assertIsNotNone(proxy)
                tok = dg.resident_bar_panel_token()
                t0 = time.monotonic()
                res = subprocess.run(
                    ["bash", "-c", f'source "{HYPR_DIR}/bar-panel.sh"; bar_panel_toggle sound'],
                    env=env, capture_output=True, text=True, timeout=3.0,
                )
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertEqual(res.returncode, 0, res.stderr)
                # Must finish well before the 150 ms dismiss sleeps and far below the 500 ms poll cap.
                self.assertLess(elapsed_ms, 120.0, f"bar_panel_toggle took {elapsed_ms:.1f} ms")
                # Dismiss still runs to completion with the original generation token.
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not marker.exists():
                    time.sleep(0.02)
                self.assertTrue(marker.exists(), "detached dismiss command did not run")
                self.assertEqual(marker.read_text(), str(tok))
                # Sound remains the pidfile owner after the old panel releases its proxy.
                dg.release_resident_bar_panel(token=tok)
                pidfile = Path(rt) / f"demiarch-bar-panel.{os.getuid()}"
                self.assertTrue(pidfile.exists())
                self.assertEqual(pidfile.read_text().strip().split()[0], "sound")
            finally:
                dg.release_resident_bar_panel()
                if old_rt is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_rt


@unittest.skipUnless(dg is not None, "demiarch_gtk unavailable")
class BatchedPlacementAndTraceTests(unittest.TestCase):
    def setUp(self):
        import contextlib
        import threading
        import socket
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory(prefix="demiarch-batch-"))
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": self.tmp,
            "XDG_CONFIG_HOME": self.tmp,
            "HYPRLAND_INSTANCE_SIGNATURE": "batch",
        }))
        for key in ("DEMIARCH_PANEL_TIMING", "DEMIARCH_PANEL_TIMING_ID", "DEMIARCH_PANEL_TIMING_FILE"):
            os.environ.pop(key, None)
        hdir = Path(self.tmp) / "hypr" / "batch"
        hdir.mkdir(parents=True)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(hdir / ".socket.sock"))
        self.server.listen(8)
        self.server.settimeout(0.05)
        self.clients = [{
            "address": "0xabc", "class": "org.demiarch.panel.northeast",
            "pid": os.getpid(), "mapped": True, "at": [2292, 52], "size": [260, 269],
        }]
        self.monitors = [{
            "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
            "scale": 1.5, "transform": 0, "focused": True, "reserved": [0, 44, 0, 44],
        }]
        self.seen = []
        self.bad_batch = None
        self.stop = threading.Event()

        def serve():
            import json
            while not self.stop.is_set():
                try:
                    conn, _ = self.server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    conn.settimeout(1)
                    try:
                        command = conn.recv(65536).decode()
                        self.seen.append(command)
                        clients = json.dumps(self.clients)
                        monitors = json.dumps(self.monitors)
                        if command == "[[BATCH]]j/clients;j/monitors":
                            reply = self.bad_batch if self.bad_batch is not None else (
                                clients + "\n\n\n\n" + monitors + "\n")
                        elif command == "j/clients":
                            reply = clients
                        elif command == "j/monitors":
                            reply = monitors
                        elif command == "j/cursorpos":
                            reply = json.dumps({"x": 2400, "y": 20})
                        elif command.startswith("/dispatch ") and "window.move" in command:
                            m = re.search(r"x = (-?\d+), y = (-?\d+)", command)
                            self.clients[0]["at"] = [int(m.group(1)), int(m.group(2))]
                            reply = "ok"
                        else:
                            reply = "ok"
                        conn.sendall(reply.encode())
                    except OSError:
                        pass

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        self.stack.callback(self.finish)

    def finish(self):
        self.stop.set()
        self.thread.join(timeout=2)
        self.server.close()

    def placer(self):
        p = object.__new__(dg.FloatingPopupPlacer)
        with mock.patch.object(dg, "prepare_corner_placement", return_value=True), \
                mock.patch.object(dg.FloatingPopupPlacer, "_capture_launch_cursor"):
            dg.FloatingPopupPlacer.__init__(
                p, None, "northeast", "org.demiarch.panel.northeast")
        from types import SimpleNamespace
        p.window = SimpleNamespace(_popup_dim_window=None, get_mapped=lambda: True)
        p._launch_cursor = (2400, 20)
        self.seen.clear()
        return p

    def test_place_confirm_and_settle_use_one_batch(self):
        batch = "[[BATCH]]j/clients;j/monitors"
        p = self.placer()
        p.place_once()
        self.assertEqual(self.seen, [batch])

        self.seen.clear()
        self.assertTrue(p._placement_confirmed())
        self.assertEqual(self.seen, [batch])

        self.seen.clear()
        self.clients[0]["at"] = [2292, 57]
        p.settle_check()
        self.assertEqual(self.seen[0], batch)
        self.assertEqual(len([c for c in self.seen if c.startswith("j/")]), 0)
        self.assertEqual(self.clients[0]["at"], [2292, 52])

    def test_unreadable_batch_falls_back_to_separate_queries(self):
        batch = "[[BATCH]]j/clients;j/monitors"
        p = self.placer()
        for bad in ("unknown request", "[]\n\n\nnot-json", "{} \n\n\n []"):
            self.bad_batch = bad
            for action in (p.place_once, p._placement_confirmed, p.settle_check):
                self.seen.clear()
                action()
                self.assertEqual(self.seen[:3], [batch, "j/clients", "j/monitors"])
        self.assertEqual(self.clients[0]["at"], [2292, 52])

    def test_json_trace_is_opt_in_and_records_stages(self):
        import json
        path = Path(self.tmp) / "timing-frames.jsonl"
        with mock.patch.object(dg, "_panel_trace", None):
            self.placer()
            self.assertFalse(path.exists())

            handlers = {}
            window = mock.MagicMock()
            window._cancelled = False
            window.get_realized.return_value = False
            window.get_mapped.return_value = True
            window.connect.side_effect = lambda name, cb: handlers.setdefault(name, []).append(cb)
            os.environ["DEMIARCH_PANEL_TIMING"] = "1"
            with mock.patch.object(dg, "prepare_corner_placement", return_value=True), \
                    mock.patch.object(dg.FloatingPopupPlacer, "_capture_launch_cursor"), \
                    mock.patch.object(dg, "close_notification_center"), \
                    mock.patch.object(dg, "prefetch_popup_animation"), \
                    mock.patch.object(dg, "GLib"):
                p = dg.FloatingPopupPlacer(window, "northeast", "org.demiarch.panel.northeast")
            p._launch_cursor = (2400, 20)
            handlers["realize"][0](window)
            handlers["map"][0](window)
            tick = window.add_tick_callback.call_args.args[0]
            self.assertFalse(tick(window, None))
            p.place_once()
            events = [json.loads(line) for line in path.read_text().splitlines()]
            stages = [e["stage"] for e in events]
            for stage in ("process_start", "realize", "map", "first_frame_tick",
                          "placement_start", "hyprctl"):
                self.assertIn(stage, stages)
            self.assertEqual(len({e["trace"] for e in events}), 1)
            self.assertGreater(p._trace["socket_calls"], 0)

    def test_menu_client_forwards_timing_only_when_enabled(self):
        import json
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "demiarch_menu_timing_test", HYPR_DIR / "demiarch_menu.py")
        menu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(menu)
        args = menu.build_parser().parse_args(["run", "--menu-id", "power", "--title", "Power", "--stdin-format", "json"])
        spec_data = {
            "menu_id": "power", "title": "Power", "subtitle": "", "anchor": "northeast",
            "width": 260, "searchable": False, "placeholder": "",
        }
        sent = []

        def send(payload, timeout_s=None):
            sent.append(payload)
            return {"outcome": "closed"}

        with mock.patch.object(menu, "_load_spec", return_value=spec_data), \
                mock.patch.object(menu, "_send_daemon_request", side_effect=send), \
                mock.patch.object(menu, "compute_placement", return_value={}), \
                mock.patch.object(menu, "record_last"):
            # The placement helper only needs the item count.
            spec_data["items"] = [{"id": "Lock", "label": "Lock"}]
            menu.cmd_run(args)
            os.environ["DEMIARCH_PANEL_TIMING"] = "1"
            menu.cmd_run(args)
        self.assertEqual(len(sent), 2)
        self.assertNotIn("timing", sent[0])
        self.assertEqual(sent[1]["timing"]["panel"], "power")

        os.environ.pop("DEMIARCH_PANEL_TIMING", None)
        with mock.patch.object(dg, "_panel_trace", None), \
                mock.patch.object(dg, "_panel_trace_forwarded", False):
            dg.forward_panel_timing(sent[1]["timing"])
            self.assertTrue(dg._panel_trace_on())
            events = [json.loads(line) for line in
                      (Path(self.tmp) / "timing-frames.jsonl").read_text().splitlines()]
            self.assertEqual(events[0]["stage"], "process_start")
            self.assertTrue(events[0]["resident"])
            dg.forward_panel_timing(None)
            self.assertFalse(dg._panel_trace_on())


if __name__ == "__main__":
    unittest.main(verbosity=2)
