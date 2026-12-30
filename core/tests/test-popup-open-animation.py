#!/usr/bin/env python3
"""Popup open/close opacity animation: timing, geometry, settings, and cancel."""
import atexit
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.normpath(os.path.join(TESTS, "..", "desktops", "shared", "hypr"))
sys.path.insert(0, HYPR)
sys.dont_write_bytecode = True

_tmp = tempfile.mkdtemp(prefix="demiarch-popup-anim-")
atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
for key, sub in (("HOME", ""), ("XDG_CONFIG_HOME", ".config"),
                 ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache"),
                 ("XDG_DATA_HOME", ".local/share"), ("XDG_RUNTIME_DIR", "run")):
    path = os.path.join(_tmp, sub) if sub else _tmp
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.environ[key] = path
os.environ["GDK_BACKEND"] = "x11"

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
import demiarch_gtk as dg

BAR_CONFIG = os.path.join(_tmp, ".config", "demiarch", "bar.json")


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def pump(ms=0):
    end = GLib.get_monotonic_time() + ms * 1000
    while True:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if GLib.get_monotonic_time() >= end:
            break
        GLib.usleep(1000)


def write_cfg(data):
    os.makedirs(os.path.dirname(BAR_CONFIG), exist_ok=True)
    with open(BAR_CONFIG, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


class PopupAnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dg.init()

    def setUp(self):
        dg._popup_anim_enabled_cache = None
        write_cfg({})

    def _enable_anim(self):
        dg._popup_anim_enabled_cache = None
        write_cfg({"popup_anim": True})
        return mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}), \
            mock.patch.object(dg, "hyprctl_json", return_value={"int": 1})

    def test_animation_starts_only_after_reveal(self):
        env, query = self._enable_anim()
        with env, query:
            win = dg.CornerPanelWindow("Anim", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            win.show_all()
            pump(20)
            self.assertTrue(placer._hidden_for_placement)
            self.assertAlmostEqual(win.get_opacity(), 0.0, places=2)
            self.assertIsNone(getattr(win, "_popup_opacity_anim", None))
            placer._reveal_window(force=True)
            anim = getattr(win, "_popup_opacity_anim", None)
            self.assertIsNotNone(anim)
            self.assertTrue(anim.running)
            self.assertAlmostEqual(win.get_opacity(), dg.POPUP_OPEN_START_OPACITY, places=2)
            pump(180)
            self.assertFalse(anim.running)
            self.assertAlmostEqual(win.get_opacity(), 1.0, places=2)
            win.destroy()
            pump()

    def test_animation_does_not_change_requested_geometry(self):
        env, query = self._enable_anim()
        moves = []

        def fake_dispatch(expr):
            moves.append(expr)
            return True

        with env, query:
            win = dg.CornerPanelWindow("Geom", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._hypr_dispatch = fake_dispatch
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            win.show_all()
            pump(20)
            before_size = tuple(win.get_size())
            before_pos = tuple(win.get_position())
            placer._reveal_window(force=True)
            samples = []
            deadline = time.monotonic() + 0.2
            while time.monotonic() < deadline:
                pump(16)
                samples.append((tuple(win.get_size()), tuple(win.get_position()), float(win.get_opacity())))
            self.assertTrue(samples)
            for size, pos, _opacity in samples:
                self.assertEqual(size, before_size)
                self.assertEqual(pos, before_pos)
            self.assertEqual(moves, [])
            self.assertAlmostEqual(win.get_opacity(), 1.0, places=2)
            win.destroy()
            pump()

    def test_popup_anim_off_and_hyprland_animations_off_reveal_instantly(self):
        write_cfg({"popup_anim": False})
        dg._popup_anim_enabled_cache = None
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}), \
             mock.patch.object(dg, "hyprctl_json", return_value={"int": 1}):
            self.assertFalse(dg.popup_animation_enabled())
            win = dg.CornerPanelWindow("Off", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            placer._reveal_window(force=True)
            self.assertAlmostEqual(win.get_opacity(), 1.0, places=2)
            anim = getattr(win, "_popup_opacity_anim", None)
            self.assertTrue(anim is None or not anim.running)
            win.destroy()
            pump()

        write_cfg({"popup_anim": True})
        dg._popup_anim_enabled_cache = None
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}), \
             mock.patch.object(dg, "hyprctl_json", return_value={"int": 0}):
            self.assertFalse(dg.popup_animation_enabled())
            win = dg.CornerPanelWindow("HyprOff", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            placer._reveal_window(force=True)
            self.assertAlmostEqual(win.get_opacity(), 1.0, places=2)
            anim = getattr(win, "_popup_opacity_anim", None)
            self.assertTrue(anim is None or not anim.running)
            win.destroy()
            pump()

        # Query failure fails safe to no animation.
        dg._popup_anim_enabled_cache = None
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}), \
             mock.patch.object(dg, "hyprctl_json", return_value=None):
            self.assertFalse(dg.popup_animation_enabled())

    def test_cancel_before_reveal_never_shows(self):
        env, query = self._enable_anim()
        cp = load("calendar_panel_anim_cancel", "calendar-panel.py")
        with env, query:
            panel = cp.CalendarPanel(dg, Gtk, GLib, __import__("gi").repository.Gdk)
            placer = panel._placer
            placer.schedule = lambda initial=False: None
            placer._hidden_for_placement = True
            panel.win.set_opacity(0.0)
            panel.show()
            pump(20)
            panel.shutdown()
            pump(20)
            self.assertFalse(panel.win.get_visible())
            self.assertFalse(placer._active)
            placer._reveal_window(force=True)
            pump(30)
            self.assertFalse(panel.win.get_visible())
            self.assertAlmostEqual(panel.win.get_opacity(), 0.0, places=2)
            anim = getattr(panel.win, "_popup_opacity_anim", None)
            self.assertTrue(anim is None or not anim.running)

    def test_close_fades_then_destroys(self):
        env, query = self._enable_anim()
        with env, query:
            win = dg.CornerPanelWindow("Close", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._hidden_for_placement = True
            win.show_all()
            pump(10)
            placer._reveal_window(force=True)
            pump(180)
            self.assertAlmostEqual(win.get_opacity(), 1.0, places=2)
            destroyed = []
            win.connect("destroy", lambda *_: destroyed.append(time.monotonic()))
            t0 = time.monotonic()
            win.close()
            pump(20)
            self.assertEqual(destroyed, [], "window destroyed before the close fade")
            self.assertTrue(win.get_visible())
            self.assertLess(win.get_opacity(), 1.0)
            pump(140)
            self.assertTrue(destroyed, "window was not destroyed after the close fade")
            self.assertGreaterEqual(destroyed[0] - t0, 0.05)

    def test_bar_sh_get_set_popup_anim(self):
        bar = os.path.join(HYPR, "bar.sh")
        env = os.environ.copy()
        got = subprocess.run(["bash", bar, "get", "popup_anim"], env=env, capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(got.stdout.strip(), "True")
        off = subprocess.run(["bash", bar, "set", "popup_anim", "off"], env=env, capture_output=True, text=True)
        self.assertEqual(off.returncode, 0, off.stderr)
        got = subprocess.run(["bash", bar, "get", "popup_anim"], env=env, capture_output=True, text=True)
        self.assertEqual(got.stdout.strip(), "False")
        on = subprocess.run(["bash", bar, "set", "popup_anim", "on"], env=env, capture_output=True, text=True)
        self.assertEqual(on.returncode, 0, on.stderr)
        got = subprocess.run(["bash", bar, "get", "popup_anim"], env=env, capture_output=True, text=True)
        self.assertEqual(got.stdout.strip(), "True")
        with open(BAR_CONFIG, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertIs(saved.get("popup_anim"), True)


    def test_compositor_unhide_waits_until_content_opacity_is_nonzero(self):
        with open(os.path.join(HYPR, "rules.lua"), encoding="utf-8") as fh:
            rules_src = fh.read()
        self.assertIn('name = "bar-popup-hidden"', rules_src)
        self.assertIn('match = { tag = "demiarch-popup-hidden" }', rules_src)
        self.assertIn('opacity = "0 override 0 override"', rules_src)
        self.assertIn("no_focus = true", rules_src)
        self.assertIn("no_shadow = true", rules_src)

        # Fade-on: non-zero content opacity is applied BEFORE untagging the hidden rule.
        env, query = self._enable_anim()
        with env, query:
            win = dg.CornerPanelWindow("OrderOn", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._compositor_hidden = True
            placer._client_address = "0xabc"
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            events = []
            orig_set_opacity = win.set_opacity

            def track_opacity(v):
                events.append(("opacity", float(v)))
                return orig_set_opacity(v)

            win.set_opacity = track_opacity
            placer._hypr_dispatch = lambda expr: (events.append(("dispatch", expr)), True)[1]
            placer._reveal_window(force=True)
            unhide_idx = next(
                i for i, (kind, val) in enumerate(events)
                if kind == "dispatch" and "-demiarch-popup-hidden" in val
            )
            prior_opacities = [val for kind, val in events[:unhide_idx] if kind == "opacity"]
            self.assertTrue(prior_opacities, events)
            self.assertGreater(prior_opacities[-1], 0.0, events)
            self.assertTrue(
                any(kind == "dispatch" and "hl.dsp.focus" in val for kind, val in events[unhide_idx:]),
                events,
            )
            win.destroy()
            pump()

    def test_popup_anim_off_reveals_in_one_step_before_unhide(self):
        write_cfg({"popup_anim": False})
        dg._popup_anim_enabled_cache = None
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}), \
             mock.patch.object(dg, "hyprctl_json", return_value={"int": 1}):
            win = dg.CornerPanelWindow("OneStep", width=320, height=200, anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._compositor_hidden = True
            placer._client_address = "0xdef"
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            events = []
            orig_set_opacity = win.set_opacity

            def track_opacity(v):
                events.append(("opacity", float(v)))
                return orig_set_opacity(v)

            win.set_opacity = track_opacity
            placer._hypr_dispatch = lambda expr: (events.append(("dispatch", expr)), True)[1]
            placer._reveal_window(force=True)
            opacity_steps = [val for kind, val in events if kind == "opacity"]
            self.assertEqual(opacity_steps, [1.0], events)
            unhide_idx = next(
                i for i, (kind, val) in enumerate(events)
                if kind == "dispatch" and "-demiarch-popup-hidden" in val
            )
            self.assertEqual(events[0], ("opacity", 1.0), events)
            self.assertGreater(unhide_idx, 0, events)
            anim = getattr(win, "_popup_opacity_anim", None)
            self.assertTrue(anim is None or not anim.running)
            win.destroy()
            pump()

    def test_reveal_does_not_block_on_async_animation_prefetch(self):
        import threading
        write_cfg({"popup_anim": True})
        dg._popup_anim_enabled_cache = None
        gate = threading.Event()
        slow = threading.Thread(target=gate.wait, args=(5.0,), daemon=True)
        slow.start()
        old_prefetch = dg._popup_anim_prefetch
        dg._popup_anim_prefetch = slow
        try:
            with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-anim"}):
                t0 = time.monotonic()
                enabled = dg.popup_animation_enabled()
                elapsed = time.monotonic() - t0
                self.assertTrue(enabled)
                self.assertLess(elapsed, 0.02)
        finally:
            dg._popup_anim_prefetch = old_prefetch
            gate.set()
            slow.join(timeout=1)

    def test_helper_can_drive_a_second_widget(self):
        a = Gtk.Window()
        b = Gtk.Window()
        anim = dg.PopupOpacityAnimation([a])
        anim.add_target(b)
        anim._apply(0.4)
        self.assertAlmostEqual(a.get_opacity(), 0.4, places=2)
        self.assertAlmostEqual(b.get_opacity(), 0.4, places=2)
        a.destroy()
        b.destroy()


PROCESS_WRAPPER = r"""
import json, os, runpy, sys, time
hypr, script = os.environ["POPUP_TEST_HYPR"], sys.argv[1]
mode = os.environ.get("POPUP_TEST_MODE", "normal")
log_path = os.environ["POPUP_TEST_LOG"]
sys.path.insert(0, hypr)

def record(event, **kw):
    kw["event"] = event
    kw["time"] = time.monotonic()
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(kw) + "\n")

patched = False

def patch(dg):
    global patched
    patched = True
    from gi.repository import Gtk, GLib
    windows = {}

    def track(window):
        if window is None or id(window) in windows:
            return
        windows[id(window)] = window
        original = window.set_opacity
        def set_opacity(value):
            original(value)
            record("opacity", value=float(value))
        window.set_opacity = set_opacity
        window.connect("destroy", lambda *_: record("destroyed"))
        window.connect("map-event", lambda *_: (record("mapped"), False)[1])

    orig_init = dg.FloatingPopupPlacer.__init__
    def init(self, *a, **kw):
        orig_init(self, *a, **kw)
        track(self.window)
        dg_self = self

        def check_map():
            w = dg_self.window
            if not dg_self._active:
                return False
            if w is not None and w.get_mapped() and mode != "hold":
                dg_self._content_ready = True
                dg_self._reveal_window(force=True)
                return False
            return True
        GLib.timeout_add(30, check_map)

    dg.FloatingPopupPlacer.__init__ = init

    if mode == "hold":
        dg.FloatingPopupPlacer._placement_confirmed = lambda self: False
        dg.FloatingPopupPlacer._safety_reveal = lambda self: False

    orig_close = dg.start_popup_close_animation
    def close_anim(window, on_done):
        record("fade-out")
        if mode == "stuck":
            dg.PopupOpacityAnimation._tick = lambda self: True
        return orig_close(window, on_done)
    dg.start_popup_close_animation = close_anim

    orig_main = Gtk.main
    def main(*a, **kw):
        record("main")
        return orig_main(*a, **kw)
    Gtk.main = main

    orig_install = dg.install_shutdown_signals
    def install(*a, **kw):
        result = orig_install(*a, **kw)
        record("calendar-handler")
        if mode == "before-main":
            record("before-main")
            os.kill(os.getpid(), 15)
        return result
    dg.install_shutdown_signals = install

import importlib.abc
import importlib.machinery

class Loader(importlib.abc.Loader):
    def __init__(self, base):
        self.base = base
    def create_module(self, spec):
        return self.base.create_module(spec)
    def exec_module(self, module):
        self.base.exec_module(module)
        if not patched:
            patch(module)

class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "demiarch_gtk":
            sys.meta_path.remove(self)
            spec = importlib.machinery.PathFinder.find_spec(fullname, path)
            if spec is not None:
                spec.loader = Loader(spec.loader)
            return spec
        return None

sys.meta_path.insert(0, Finder())

sys.argv = sys.argv[1:]
runpy.run_path(script, run_name="__main__")
"""


FAKE_HYPRCTL = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if "animations:enabled" in args:
    with open(os.environ["POPUP_TEST_QUERIES"], "a") as fh:
        fh.write("animations\n")
    print(json.dumps({"int": 1}))
elif "cursorpos" in args:
    print(json.dumps({"x": 700, "y": 550}))
elif "clients" in args:
    print("[]")
elif "monitors" in args:
    print(json.dumps([{"name": "DP-1", "x": 0, "y": 0, "width": 1280, "height": 800,
                       "scale": 1.0, "transform": 0, "reserved": [0, 44, 0, 44], "focused": True}]))
elif "getoption" in args:
    print(json.dumps({"int": 3}))
"""


class PopupSignalProcessTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="demiarch-popup-signal-")
        self.addCleanup(self.dir.cleanup)
        self.base = self.dir.name
        self.procs = []
        self.addCleanup(self.cleanup_procs)
        bindir = os.path.join(self.base, "bin")
        os.makedirs(bindir)
        for name, content in (("hyprctl", FAKE_HYPRCTL), ("bluetoothctl", "#!/bin/sh\nexit 1\n"),
                              ("nmcli", "#!/bin/sh\nexit 1\n")):
            path = os.path.join(bindir, name)
            with open(path, "w") as fh:
                fh.write(content)
            os.chmod(path, 0o755)
        self.log = os.path.join(self.base, "events.jsonl")
        self.wrapper = os.path.join(self.base, "wrapper.py")
        with open(self.wrapper, "w") as fh:
            fh.write(PROCESS_WRAPPER)
        self.env = os.environ.copy()
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                    "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
            path = os.path.join(self.base, key)
            os.makedirs(path, mode=0o700)
            self.env[key] = path
        self.env.update({
            "HYPRLAND_INSTANCE_SIGNATURE": "test-signal",
            "PATH": bindir + os.pathsep + self.env.get("PATH", ""),
            "POPUP_TEST_HYPR": HYPR,
            "POPUP_TEST_LOG": self.log,
            "POPUP_TEST_QUERIES": os.path.join(self.base, "queries"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.env.pop("WAYLAND_DISPLAY", None)

    def cleanup_procs(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
            if p.stderr:
                p.stderr.close()

    def events(self):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return [json.loads(line) for line in fh if line.strip()]
        except FileNotFoundError:
            return []

    def wait_for(self, predicate, proc, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate(self.events()):
                return
            if proc.poll() is not None:
                break
            time.sleep(0.01)
        err = ""
        if proc.poll() is not None and proc.stderr:
            err = proc.stderr.read()
        self.fail("condition not reached: %r\n%s" % (self.events(), err))

    def start(self, app, mode="normal"):
        env = dict(self.env, POPUP_TEST_MODE=mode)
        script = os.path.join(HYPR, "calendar-panel.py" if app == "calendar" else "bluetooth.py")
        args = [sys.executable, self.wrapper, script]
        if app != "calendar":
            args += ["--anchor", "southeast"]
        p = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        return p

    def relaunch(self, app):
        if app == "calendar":
            args = [sys.executable, os.path.join(HYPR, "calendar-panel.py")]
        else:
            args = ["bash", os.path.join(HYPR, "bluetooth.sh"), "--anchor", "southeast"]
        p = subprocess.Popen(args, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    def wait_revealed(self, p):
        def ready(events):
            names = [e["event"] for e in events]
            return "main" in names and any(
                e["event"] == "opacity" and e["value"] >= 0.999 for e in events)
        self.wait_for(ready, p)

    def x_windows(self, pid):
        out = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
                             capture_output=True, text=True)
        return out.stdout.split()

    def end_case(self):
        self.cleanup_procs()
        self.procs = []
        for path in (self.log, self.env["POPUP_TEST_QUERIES"]):
            if os.path.exists(path):
                os.remove(path)
        shutil.rmtree(self.env["XDG_RUNTIME_DIR"])
        os.makedirs(self.env["XDG_RUNTIME_DIR"], mode=0o700)

    def test_second_launch_after_reveal_fades_destroys_and_exits(self):
        for app in ("calendar", "bluetooth"):
            with self.subTest(app=app):
                try:
                    first = self.start(app)
                    self.wait_revealed(first)
                    windows = self.x_windows(first.pid)
                    self.assertTrue(windows, "revealed popup has no visible X window")
                    with open(self.env["POPUP_TEST_QUERIES"]) as fh:
                        self.assertEqual(fh.read().splitlines(), ["animations"])
                    t0 = time.monotonic()
                    second = self.relaunch(app)
                    first.wait(timeout=0.4)
                    self.assertLess(time.monotonic() - t0, 0.4)
                    second.wait(timeout=3)
                    self.assertEqual(second.returncode, 0)
                    ev = self.events()
                    names = [e["event"] for e in ev]
                    self.assertIn("fade-out", names, ev)
                    self.assertIn("destroyed", names, ev)
                    self.assertLess(names.index("fade-out"), names.index("destroyed"))
                    self.assertEqual(self.x_windows(first.pid), [])
                    for xid in windows:
                        info = subprocess.run(["xwininfo", "-id", xid], capture_output=True, text=True)
                        self.assertNotEqual(info.returncode, 0, info.stdout)
                finally:
                    self.end_case()

    def test_quick_double_launch_never_shows(self):
        for app in ("calendar", "bluetooth"):
            for gap in (0.05, 0.15):
                with self.subTest(app=app, gap=gap):
                    try:
                        first = self.start(app, mode="hold")
                        time.sleep(gap)
                        if app == "bluetooth":
                            # The Bluetooth launcher can toggle only after the panel registers.
                            pidfile = os.path.join(self.env["XDG_RUNTIME_DIR"],
                                                   "demiarch-bar-panel.%d" % os.getuid())
                            deadline = time.monotonic() + 5
                            while time.monotonic() < deadline:
                                try:
                                    with open(pidfile) as fh:
                                        if fh.read().split()[-1:] == [str(first.pid)]:
                                            break
                                except FileNotFoundError:
                                    pass
                                time.sleep(0.01)
                        second = self.relaunch(app)
                        second.wait(timeout=5)
                        self.assertEqual(second.returncode, 0)
                        first.wait(timeout=1)
                        ev = self.events()
                        self.assertNotIn("fade-out", [e["event"] for e in ev], ev)
                        self.assertFalse(any(e["event"] == "opacity" and e["value"] > 0.01 for e in ev), ev)
                        self.assertEqual(self.x_windows(first.pid), [])
                    finally:
                        self.end_case()


    def test_launcher_double_click_race_network_and_bluetooth(self):
        """Real network-manager.sh and bluetooth.sh double launches at 5, 50, 150 ms
        leave at most one process, which exits cleanly with nothing shown."""
        pidfile = os.path.join(self.env["XDG_RUNTIME_DIR"],
                               "demiarch-bar-panel.%d" % os.getuid())
        for app, launcher in (("network-manager", "network-manager.sh"),
                              ("bluetooth", "bluetooth.sh")):
            for gap in (0.005, 0.05, 0.15):
                with self.subTest(app=app, gap=gap):
                    try:
                        cmd = ["bash", os.path.join(HYPR, launcher), "--anchor", "southeast"]
                        first = subprocess.Popen(cmd, env=self.env,
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        self.procs.append(first)
                        time.sleep(gap)
                        second = subprocess.Popen(cmd, env=self.env,
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        self.procs.append(second)
                        second.wait(timeout=5)
                        self.assertEqual(second.returncode, 0)
                        first.wait(timeout=5)
                        # After both finish, neither process is left running and no window is visible.
                        self.assertIsNotNone(first.poll())
                        self.assertIsNotNone(second.poll())
                        self.assertEqual(self.x_windows(first.pid), [])
                        self.assertEqual(self.x_windows(second.pid), [])
                        self.assertFalse(os.path.exists(pidfile))
                    finally:
                        self.end_case()

    def test_signal_before_reveal_real_process_is_immediate(self):
        for app, mode in (("calendar", "hold"), ("calendar", "before-main"), ("bluetooth", "hold")):
            with self.subTest(app=app, mode=mode):
                try:
                    first = self.start(app, mode=mode)
                    if mode != "before-main":
                        self.wait_for(lambda ev: {"main", "mapped"} <= {e["event"] for e in ev}, first)
                        t0 = time.monotonic()
                        first.send_signal(signal.SIGTERM)
                        first.wait(timeout=0.4)
                        self.assertLess(time.monotonic() - t0, 0.4)
                    else:
                        first.wait(timeout=5)
                    ev = self.events()
                    self.assertIn("destroyed", [e["event"] for e in ev], ev)
                    self.assertNotIn("fade-out", [e["event"] for e in ev], ev)
                    self.assertFalse(any(e["event"] == "opacity" and e["value"] > 0.01 for e in ev), ev)
                    if mode == "before-main":
                        self.assertNotIn("main", [e["event"] for e in ev], ev)
                finally:
                    self.end_case()

    def test_signal_after_reveal_forces_exit_if_fade_stalls(self):
        for app in ("calendar", "bluetooth"):
            with self.subTest(app=app):
                try:
                    first = self.start(app, mode="stuck")
                    self.wait_revealed(first)
                    t0 = time.monotonic()
                    first.send_signal(signal.SIGTERM)
                    code = first.wait(timeout=1)
                    elapsed = time.monotonic() - t0
                    self.assertEqual(code, 128 + signal.SIGTERM)
                    self.assertGreaterEqual(elapsed, 0.15)
                    self.assertLess(elapsed, 0.35)
                    self.assertEqual(self.x_windows(first.pid), [])
                finally:
                    self.end_case()


class PopupPreRevealSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dg.init()

    def test_pre_reveal_sigterm_does_not_fade(self):
        cp = load("calendar_panel_signal_pre_reveal", "calendar-panel.py")
        previous = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, previous)
        with mock.patch.object(dg, "popup_animation_enabled", return_value=True):
            # The corner popup must not reveal even if animation is enabled.
            with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-signal"}), \
                 mock.patch.object(dg, "hyprctl_json", return_value={"int": 1}):
                win = dg.CornerPanelWindow("Signal", width=320, height=200,
                                           anchor="southeast", app_id="sound")
                win._placer.schedule = lambda initial=False: None
                win._placer._hidden_for_placement = True
                win.set_opacity(0.0)
                win.show_all()
                pump(20)
                destroyed = []
                win.connect("destroy", lambda *_: destroyed.append(True))
                handler = signal.getsignal(signal.SIGTERM)
                with mock.patch.object(dg, "start_popup_close_animation") as fade, \
                     mock.patch.object(Gtk, "main_level", return_value=1), \
                     mock.patch.object(Gtk, "main_quit"):
                    with self.assertRaises(SystemExit) as cm:
                        handler(signal.SIGTERM, None)
                    self.assertEqual(cm.exception.code, 128 + signal.SIGTERM)
                    fade.assert_not_called()
                self.assertEqual(destroyed, [True])
                self.assertFalse(win.get_visible())
                self.assertFalse(win._placer._active)
                win._placer._reveal_window(force=True)
                self.assertAlmostEqual(win.get_opacity(), 0.0, places=2)

            for loop_level in (0, 1):
                with self.subTest(calendar_loop=loop_level):
                    rt = tempfile.mkdtemp(prefix="demiarch-cal-signal-", dir=_tmp)
                    panels = []

                    def install(on_shutdown=None, **kw):
                        panels.append((on_shutdown, kw))

                    with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-signal"}), \
                         mock.patch.object(dg, "hyprctl_json", return_value={"int": 1}), \
                         mock.patch.object(cp, "state_dir", return_value=rt), \
                         mock.patch.object(dg, "install_shutdown_signals", side_effect=install):
                        def main():
                            callback, kw = panels[0]
                            self.assertTrue(kw.get("quit_loop", True))
                            with mock.patch.object(Gtk, "main_level", return_value=loop_level):
                                with mock.patch.object(dg, "start_popup_close_animation") as fade:
                                    windows = [w for w in Gtk.Window.list_toplevels()
                                               if w.get_title() == "Calendar" and w.get_visible()]
                                    self.assertTrue(windows)
                                    result = callback()
                                    self.assertIsNot(result, dg.POPUP_SHUTDOWN_DEFERRED)
                                    fade.assert_not_called()
                                    for w in windows:
                                        self.assertFalse(w.get_visible())
                                        self.assertAlmostEqual(w.get_opacity(), 0.0, places=2)
                        real_patch = mock.patch.object(dg.FloatingPopupPlacer, "schedule", lambda *a, **kw: None)
                        with real_patch, \
                             mock.patch.object(dg.FloatingPopupPlacer, "_safety_reveal", lambda self: False), \
                             mock.patch.object(Gtk, "main", side_effect=main), \
                             mock.patch.object(Gtk, "main_quit"):
                            self.assertEqual(cp.run_panel(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
