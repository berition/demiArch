#!/usr/bin/env python3
"""Settings windows fit their monitor before mapping, and Hyprland centres them (#609).

  xvfb-run -a python3 core/tests/test-displays-placement-609.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr")
sys.path.insert(0, HYPR)

try:
    import demiarch_gtk as dg
    HAVE_GTK = True
except Exception:  # GTK3 / python-gobject missing
    HAVE_GTK = False


def rect(x, y, width, height):
    return SimpleNamespace(x=x, y=y, width=width, height=height)


class Monitor:
    """GDK reports application pixels; the inputs here are the monitor's physical pixels."""

    def __init__(self, x, y, width, height, scale=1, workarea=None):
        self.geometry = rect(x, y, int(width / scale), int(height / scale))
        self.workarea = workarea or self.geometry
        self.scale = scale

    def get_geometry(self):
        return self.geometry

    def get_workarea(self):
        return self.workarea

    def get_scale_factor(self):
        return int(self.scale) + (self.scale != int(self.scale))


LUA_HARNESS = """
local handlers = {}
local active = 0
hl = {}
hl.on = function(name, fn)
  assert(name == "window.open")
  active = active + 1
  local h = { fn = fn, active = true }
  handlers[#handlers + 1] = h
  return { remove = function() if h.active then h.active = false; active = active - 1 end end }
end
hl.timer = function(fn, opts)
  assert(type(fn) == "function")
  assert(opts.timeout == 10000 and opts.type == "oneshot")
end
local win
hl.dsp = { window = {
  resize = function(a) a.kind = "resize"; return a end,
  move = function(a) a.kind = "move"; return a end,
} }
hl.dispatch = function(a)
  assert(a.window == "address:" .. win.address)
  if a.kind == "resize" then
    win.size = { x = a.x, y = a.y }
    win.at = { x = -9999, y = -9999 }
  else
    win.at = { x = a.x, y = a.y }
  end
end
@@CODE@@
win = @@WINDOW@@
local function fire(w)
  for _, h in ipairs(handlers) do
    if h.active then h.fn(w) end
  end
end
-- Other windows of the same process keep their own placement.
fire({ pid = win.pid, class = win.class, title = "Keep these display settings?",
       initial_title = "Keep these display settings?", address = "0x2", floating = true })
assert(active == 1)
fire(win)
assert(active == 0)
print(string.format("%d %d %d %d %s", win.at.x, win.at.y, win.size.x, win.size.y, win.monitor.name))
"""


def hypr_monitor(name, x, y, width, height, scale=1, transform=0,
                 reserved=(0, 44, 0, 44), focused=True):
    # Hyprland reports reserved space as [left, top, right, bottom].
    return dict(id=0 if name == "Virtual-1" else 1, name=name, x=x, y=y, width=width,
                height=height, scale=scale, transform=transform, reserved=list(reserved),
                focused=focused)


@unittest.skipUnless(HAVE_GTK, "needs GTK3 python bindings")
class SettingsWindowSize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-size-609-")
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": self.tmp.name,
            "HYPRLAND_INSTANCE_SIGNATURE": "test",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        # Existing fallback cases run without a usable hyprctl.
        self.hypr_monitors = None
        self.hypr_calls = []
        real_run = subprocess.run

        def run(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "hyprctl":
                self.hypr_calls.append(list(cmd))
                if self.hypr_monitors is None:
                    raise FileNotFoundError("hyprctl")
                if list(cmd[1:]) == ["-j", "monitors"]:
                    return subprocess.CompletedProcess(cmd, 0, json.dumps(self.hypr_monitors), "")
                if len(cmd) == 3 and cmd[1] == "eval":
                    return subprocess.CompletedProcess(cmd, 0, "ok", "")
                raise AssertionError(cmd)
            return real_run(cmd, *args, **kwargs)

        patcher = mock.patch.object(subprocess, "run", side_effect=run)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.primary = Monitor(0, 0, 1280, 800)
        # A second monitor to the right, at x=1920, scaled to 1536x864 logical pixels.
        self.second = Monitor(1920, 0, 1920, 1080, scale=1.25)
        self.monitors = [self.primary, self.second]
        self.pointer = (100, 100)
        self.save_bar({"bar_height": 32, "show_top": True, "show_bottom": False})

    def save_bar(self, cfg):
        folder = os.path.join(self.tmp.name, "demiarch")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "bar.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def open_window(self, *args):
        if not dg.Gtk.init_check()[0]:
            self.skipTest("needs a display (run under xvfb-run)")
        owner = self

        def at_point(x, y):
            for m in owner.monitors:
                g = m.geometry
                if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                    return m
            return None

        display = SimpleNamespace(
            get_default_seat=lambda: SimpleNamespace(
                get_pointer=lambda: SimpleNamespace(
                    get_position=lambda: (None, *owner.pointer))),
            get_monitor_at_point=at_point,
            get_n_monitors=lambda: len(owner.monitors),
            get_primary_monitor=lambda: owner.monitors[0] if owner.monitors else None,
            get_monitor=lambda i: owner.monitors[i] if i < len(owner.monitors) else None,
        )

        class MockGdk:
            Display = SimpleNamespace(get_default=lambda: display)

            def __getattr__(self, name):
                return getattr(real_gdk, name)

        real_gdk = dg.Gdk
        with mock.patch.object(dg, "Gdk", MockGdk()):
            win = dg.SettingsWindow(*args)
        self.addCleanup(win.destroy)
        win.disconnect_by_func(dg.Gtk.main_quit)
        self.assertFalse(win.get_mapped())
        return win

    def size(self, *args):
        return tuple(self.open_window(*args).get_default_size())

    def test_displays_on_1280x800_fits_before_mapping(self):
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))
        self.assertEqual(self.size("Displays", 1400, 900), (1280, 768))

    def test_both_default_bars_are_subtracted(self):
        os.remove(os.path.join(self.tmp.name, "demiarch", "bar.json"))
        self.assertEqual(self.size("Startup", 720, 760), (720, 800 - 2 * 44))

    def test_offset_scaled_second_monitor(self):
        self.second = Monitor(1920, -100, 1920, 1080, scale=2)
        self.monitors[1] = self.second
        self.pointer = (2000, 100)
        # 1920x1080 at scale 2 is 960x540 logical pixels.
        self.assertEqual(self.size("Displays", 1020, 700), (960, 508))
        self.pointer = (100, 100)
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))

    def test_fractional_scale_uses_logical_size(self):
        self.pointer = (2000, 100)
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))
        self.assertEqual(self.size("Large", 2000, 2000), (1536, 832))

    def test_gdk_workarea_is_used_without_subtracting_bars_twice(self):
        self.pointer = (-900, 100)
        self.monitors.append(Monitor(-1024, 0, 1024, 600, workarea=rect(-1024, 32, 1024, 528)))
        self.assertEqual(self.size("Displays", 1100, 700), (1024, 528))

    def test_auto_hide_reserves_no_space(self):
        self.save_bar({"bar_height": 44, "auto_hide": True})
        self.assertEqual(self.size("Displays", 1020, 900), (1020, 800))

    def test_missing_size_and_unknown_monitor(self):
        self.assertEqual(dg.fit_settings_size(self.primary, -1, None), (900, 640))
        self.assertEqual(dg.fit_settings_size(None, 1020, 700), (1020, 700))

    def test_mapping_does_not_reposition_the_window(self):
        import inspect
        source = inspect.getsource(dg.SettingsWindow)
        self.assertNotIn("map-event", source)
        self.assertNotIn("timeout_add", source)
        self.assertFalse(hasattr(dg, "place_settings_window"))

    def hypr_place(self, mon, title="Displays", width=1020, height=700, header=56):
        if not shutil.which("lua"):
            self.skipTest("needs lua")
        # GDK deliberately points at a different, larger monitor.
        self.monitors = [Monitor(0, 0, 3840, 2160)]
        others = [] if mon["name"] == "Virtual-1" else [
            hypr_monitor("Virtual-1", 0, 0, 3840, 2160, focused=False)]
        self.hypr_monitors = others + [mon]
        win = self.open_window(title, width, height)
        before = tuple(win.get_default_size())
        self.assertFalse(any(c[1] == "eval" for c in self.hypr_calls))
        win.realize()
        calls = [c for c in self.hypr_calls if c[1] == "eval"]
        self.assertEqual(len(calls), 1)
        left, top, right, bottom = mon["reserved"]
        window = (
            '{ pid = %d, class = "org.demiarch.float", title = %s, initial_title = %s, '
            'address = "0x1", floating = true, at = {x=0,y=0}, size = {x=%d,y=%d}, '
            'monitor = { name = %s, x=%d, y=%d, size={width=%d,height=%d}, '
            'scale=%s, transform=%d, reserved={left=%d,top=%d,right=%d,bottom=%d} } }'
            % (os.getpid(), dg._lua_string(title), dg._lua_string(title),
               before[0], before[1] + header, dg._lua_string(mon["name"]),
               mon["x"], mon["y"], mon["width"], mon["height"], mon["scale"],
               mon["transform"], left, top, right, bottom)
        )
        script = LUA_HARNESS.replace("@@CODE@@", calls[0][2]).replace("@@WINDOW@@", window)
        out = subprocess.run(["lua", "-"], input=script, capture_output=True, text=True,
                             timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)
        x, y, w, h, name = out.stdout.split()
        x, y, w, h = map(int, (x, y, w, h))
        self.hypr_calls.clear()

        mw, mh = mon["width"], mon["height"]
        if mon["transform"] in (1, 3, 5, 7):
            mw, mh = mh, mw
        mw, mh = round(mw / mon["scale"]), round(mh / mon["scale"])
        left, top, right, bottom = (max(0, v) for v in mon["reserved"])
        self.assertEqual(name, mon["name"])
        self.assertGreaterEqual(x, mon["x"] + left)
        self.assertGreaterEqual(y, mon["y"] + top)
        self.assertLessEqual(x + w, mon["x"] + mw - right)
        self.assertLessEqual(y + h, mon["y"] + mh - bottom)
        self.assertGreaterEqual(x, mon["x"])
        self.assertLessEqual(x + w, mon["x"] + mw)
        return (x, y, w, h), before

    def test_hyprland_reserves_top_and_bottom_bars(self):
        mon = hypr_monitor("Virtual-1", 0, 0, 1280, 800)
        self.assertEqual(dg.monitor_logical_rect(mon),
                         ((0, 0, 1280, 800), (0, 44, 1280, 712)))
        self.assertEqual(self.hypr_place(mon), ((130, 52, 1020, 696), (1020, 696)))
        self.assertEqual(self.hypr_place(mon, "Wallpaper Manager", 1000, 700),
                         ((140, 52, 1000, 696), (1000, 696)))
        # A smaller window keeps the size it had, header included, and stays centred.
        self.assertEqual(self.hypr_place(mon, "Sound", 720, 640),
                         ((280, 52, 720, 696), (720, 640)))

    def test_hyprland_scaled_offset_monitor_ignores_gdk_pointer(self):
        mon = hypr_monitor("HEADLESS-1", -1280, 0, 1920, 1080, scale=1.5)
        self.assertEqual(dg.monitor_logical_rect(mon),
                         ((-1280, 0, 1280, 720), (-1280, 44, 1280, 632)))
        self.assertEqual(self.hypr_place(mon),
                         ((-1150, 52, 1020, 616), (1020, 616)))

    def test_hyprland_rotated_monitor(self):
        mon = hypr_monitor("HEADLESS-1", 100, -200, 1920, 1080, scale=1.5, transform=1,
                           reserved=(20, 44, 30, 44))
        self.assertEqual(dg.monitor_logical_rect(mon),
                         ((100, -200, 720, 1280), (120, -156, 670, 1192)))
        self.assertEqual(self.hypr_place(mon),
                         ((128, 62, 654, 756), (654, 700)))
        for transform in (3, 5, 7):
            mon["transform"] = transform
            self.assertEqual(dg.monitor_logical_rect(mon)[0], (100, -200, 720, 1280))
        mon["transform"] = 2
        self.assertEqual(dg.monitor_logical_rect(mon)[0], (100, -200, 1280, 720))

    def test_hyprland_negative_reserved_is_clamped(self):
        mon = hypr_monitor("HEADLESS-1", -1280, 100, 1280, 800,
                           reserved=(-10, -44, -20, 44))
        self.assertEqual(dg.monitor_logical_rect(mon),
                         ((-1280, 100, 1280, 800), (-1280, 100, 1280, 756)))
        self.assertEqual(self.hypr_place(mon, "Large", 2000, 2000),
                         ((-1272, 108, 1264, 740), (1264, 740)))

    def test_hyprland_invalid_output_uses_gdk_fallback(self):
        real = subprocess.run.side_effect

        def invalid(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "hyprctl":
                return subprocess.CompletedProcess(cmd, 0, "not json", "")
            return real(cmd, *args, **kwargs)

        with mock.patch.object(subprocess, "run", side_effect=invalid):
            win = self.open_window("Displays", 1400, 900)
            self.assertEqual(tuple(win.get_default_size()), (1280, 768))
            self.assertFalse(win._settings_placement)

    def test_hyprland_is_not_queried_outside_hyprland(self):
        os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        self.assertEqual(self.size("Displays", 1400, 900), (1280, 768))
        self.assertEqual(self.hypr_calls, [])


LIFECYCLE_HARNESS = r"""
local codes = { @@CODES@@ }
local handlers, timers = {}, {}
local removals, moves = 0, 0
hl = {}
hl.on = function(name, fn)
  assert(name == "window.open")
  local h = { fn = fn, active = true }
  handlers[#handlers + 1] = h
  return { remove = function()
    assert(h.active, "handler removed twice")
    h.active = false
    removals = removals + 1
  end }
end
hl.timer = function(fn, opts)
  assert(opts.timeout == 10000)
  assert(opts.type == "oneshot")
  timers[#timers + 1] = { fn = fn, pending = true }
end
hl.dsp = { window = {
  resize = function(a) return a end,
  move = function(a) a.move = true; return a end,
} }
hl.dispatch = function(a)
  if a.move then moves = moves + 1 end
end

local function register(i)
  assert(load(codes[i]))()
end
local function active()
  local n = 0
  for _, h in ipairs(handlers) do if h.active then n = n + 1 end end
  return n
end
local function fire(title)
  local w = { pid = @@PID@@, class = "org.demiarch.float", title = title or "Displays",
              address = "0x1", floating = true, size = { x = 720, y = 600 },
              monitor = { x = 0, y = 0, size = { width = 1280, height = 800 },
                          scale = 1, transform = 0,
                          reserved = { left = 0, top = 44, right = 0, bottom = 44 } } }
  for _, h in ipairs(handlers) do
    if h.active then h.fn(w) end
  end
end
local function expire()
  for _, t in ipairs(timers) do
    if t.pending then
      t.pending = false
      t.fn()
    end
  end
end

@@SCENARIO@@
"""


@unittest.skipUnless(HAVE_GTK, "needs GTK3 python bindings")
class PlacementHandlers(unittest.TestCase):
    def run_lifecycle(self, scenario):
        if not shutil.which("lua"):
            self.skipTest("needs lua")
        codes = []
        for title in ("Displays", "Wallpaper Manager"):
            with mock.patch.object(subprocess, "run") as run:
                dg.prepare_settings_placement(title)
            codes.append(dg._lua_string(run.call_args.args[0][2]))
        script = (LIFECYCLE_HARNESS.replace("@@CODES@@", ", ".join(codes))
                  .replace("@@SCENARIO@@", scenario).replace("@@PID@@", str(os.getpid())))
        out = subprocess.run(["lua", "-"], input=script, capture_output=True, text=True,
                             timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_open_window_places_once_and_removes_handler(self):
        self.run_lifecycle("""
register(1)
assert(active() == 1)
fire("Another window")
assert(active() == 1 and moves == 0)
fire()
assert(active() == 0 and removals == 1 and moves == 1)
fire()
handlers[1].fn({ pid = @@PID@@, class = "org.demiarch.float", title = "Displays" })
expire()
timers[1].fn()
assert(active() == 0 and removals == 1 and moves == 1)
""")

    def test_window_that_never_opens_expires(self):
        self.run_lifecycle("""
register(1)
assert(active() == 1 and #timers == 1)
expire()
assert(active() == 0 and removals == 1 and moves == 0)
fire()
handlers[1].fn({ pid = @@PID@@, class = "org.demiarch.float", title = "Displays" })
timers[1].fn()
assert(active() == 0 and removals == 1 and moves == 0)
""")

    def test_repeated_opens_do_not_accumulate_handlers(self):
        self.run_lifecycle("""
for i = 1, 5 do
  register(1)
  assert(active() == 1)
  fire()
  assert(active() == 0)
end
assert(removals == 5 and moves == 5)

-- An earlier window's timer must not remove a later window's handler.
register(1)
assert(active() == 1)
expire()
assert(active() == 0 and removals == 6)

for i = 1, 5 do
  register(1)
  register(2)
  assert(active() == 2)
  expire()
  assert(active() == 0)
end
assert(removals == 16 and moves == 5)
register(2)
timers[1].fn()
assert(active() == 1)
fire("Wallpaper Manager")
expire()
assert(active() == 0 and removals == 17 and moves == 6)
""")


class FloatingRules(unittest.TestCase):
    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_rules_centre_settings_windows_without_forcing_a_size(self):
        # Record the matching rules for each class and whether they set a size.
        script = r"""
local rules = {}
hl = setmetatable({}, { __index = function(_, key)
  if key == "window_rule" then return function(r) rules[#rules + 1] = r end end
  return function() end
end })
dofile(arg[1])
for i = 2, #arg do
  for _, r in ipairs(rules) do
    print(table.concat({ arg[i], r.name or "", r.match and tostring(r.match.class or "") or "",
      tostring(r.size ~= nil), tostring(r.float), tostring(r.center), tostring(r.tag) }, "	"))
  end
end
"""
        # Load with the script's own arguments, keeping the same paths.
        out = subprocess.run(
            ["lua", "-", os.path.join(HYPR, "rules.lua"), "org.demiarch.float"],
            input=script, capture_output=True, text=True, check=True, timeout=10,
        ).stdout
        rows = [line.split("	")[1:] for line in out.splitlines()]

        def matches(pattern, cls):
            negative = pattern.startswith("negative:")
            if negative:
                pattern = pattern[len("negative:"):]
            found = re.search(pattern, cls) is not None
            return not found if negative else found

        for cls in ("org.demiarch.float", "demiarch-float"):
            matched = [r for r in rows if r[1] and matches(r[1], cls)]
            utility = next(r for r in matched if r[0] == "utilities-float")
            self.assertEqual(utility[2:], ["false", "true", "true", "+no-place"])
            sized = [r[0] for r in matched if r[2] == "true"]
            # Only the Displays confirmation is sized, and only by its own title.
            self.assertEqual(sized, ["displays-confirm-popup"], cls)
        others = [r for r in rows if r[1] and matches(r[1], "org.pulseaudio.pavucontrol")]
        self.assertTrue(any(r[2] == "true" for r in others))

        with open(os.path.join(HYPR, "mode-common.lua"), encoding="utf-8") as fh:
            mode = fh.read()
        floating = mode.split('name = "floating-size"', 1)[1].split("})", 1)[0]
        pattern = re.search(r'class\s*=\s*"([^"]+)"', floating)
        self.assertIsNotNone(pattern, floating)
        for cls in ("org.demiarch.float", "demiarch-float"):
            self.assertFalse(matches(pattern.group(1), cls), cls)
        self.assertTrue(matches(pattern.group(1), "com.mitchellh.ghostty"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
