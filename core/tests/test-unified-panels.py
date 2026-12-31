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
                    self.assertEqual(self._read_pidfile(), [app_id, str(proxy)])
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
        self.assertEqual(self._read_pidfile(), ["settings", str(proxy)])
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
