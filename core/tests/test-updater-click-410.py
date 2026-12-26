#!/usr/bin/env python3
"""Regression tests for the updater closing when Update is clicked (#410)."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.normpath(os.path.join(TESTS_DIR, ".."))
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
UPDATER_PY = os.path.join(HYPR_DIR, "demiarch-updater.py")


def _load_updater():
    spec = importlib.util.spec_from_file_location("demiarch_updater", UPDATER_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OverlayOverlapSourceTests(unittest.TestCase):
    def test_corner_updater_skips_bar_pill_picture_when_it_covers_the_window(self):
        with open(UPDATER_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("def _sync_bar_button_overlay(self):", src)
        self.assertIn("dg.hide_bar_button_overlay(self)", src)
        self.assertIn("dg.show_bar_button_overlay(self, self.anchor, self.request_close)", src)
        self.assertNotIn("click_through", src)
        self.assertNotIn("input_shape_combine_region", src)


@unittest.skipUnless(shutil.which("xvfb-run") and shutil.which("xdotool"), "xvfb-run and xdotool required")
class ClickUpdateXvfbTests(unittest.TestCase):
    def _run(self, anchor):
        script = r'''
import os, sys, tempfile, subprocess, time
anchor = sys.argv[1]
work = tempfile.mkdtemp(prefix="upd410-")
stub = os.path.join(work, "demiarch")
log = os.path.join(work, "stub.log")
with open(stub, "w") as fh:
    fh.write("#!/bin/sh\necho \"$*\" >> " + log + "\nsleep 2\n")
os.chmod(stub, 0o755)
os.environ["DEMIARCH_COMMAND"] = stub
os.environ["XDG_RUNTIME_DIR"] = work
os.environ["XDG_CONFIG_HOME"] = os.path.join(work, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(work, "cache")
updater = sys.argv[2]
args = [sys.executable, updater]
if anchor != "center":
    args += ["--anchor", anchor]
proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
time.sleep(1.4)
found = subprocess.check_output(["xdotool", "search", "--name", "demiArch Updater"], text=True).split()
wid = found[-1]
geo = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", wid], text=True)
vals = dict(line.split("=", 1) for line in geo.splitlines() if "=" in line)
x, y = int(vals["X"]), int(vals["Y"])
w, h = int(vals["WIDTH"]), int(vals["HEIGHT"])
bx = x + w - 560 + 501
by = y + h - 436 + 400
subprocess.check_call(["xdotool", "mousemove", str(bx), str(by)])
time.sleep(0.15)
subprocess.check_call(["xdotool", "click", "1"])
time.sleep(0.8)
alive = proc.poll() is None
mapped = subprocess.run(["xdotool", "search", "--name", "demiArch Updater"], capture_output=True).returncode == 0
started = os.path.exists(log) and "update --yes" in open(log).read()
print(f"alive={alive} mapped={mapped} started={started}")
time.sleep(2.2)
alive_end = proc.poll() is None
mapped_end = subprocess.run(["xdotool", "search", "--name", "demiArch Updater"], capture_output=True).returncode == 0
print(f"alive_end={alive_end} mapped_end={mapped_end}")
proc.terminate()
try:
    proc.wait(timeout=3)
except subprocess.TimeoutExpired:
    proc.kill()
'''
        with tempfile.TemporaryDirectory(prefix="upd410-test-") as tmp:
            path = os.path.join(tmp, "click.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(script)
            res = subprocess.run(
                ["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", sys.executable, path, anchor, UPDATER_PY],
                capture_output=True,
                text=True,
                timeout=40,
            )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("alive=True mapped=True started=True", res.stdout, res.stdout + res.stderr)
        self.assertIn("alive_end=True mapped_end=True", res.stdout, res.stdout + res.stderr)

    def test_tray_anchored_update_click_keeps_window_and_starts_update(self):
        self._run("southeast")

    def test_centered_update_click_keeps_window_and_starts_update(self):
        self._run("center")


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not available")
class StateSafetyXvfbTests(unittest.TestCase):
    def test_running_ignores_focus_out_and_idle_corner_still_dismisses(self):
        script = r'''
import importlib.util, os, sys, tempfile, time
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="upd410-state-")
spec = importlib.util.spec_from_file_location("demiarch_updater", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Gdk, GLib, Gtk, _ = mod._import_gtk()

def pump(ms=200):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

w = mod.UpdaterWindow(anchor="southeast")
w.show()
pump(200)

class FakeDG:
    def __init__(self, record):
        self.record = record
        self.shown = 0
        self.hidden = 0
    def read_bar_menu_source(self, anchor):
        return self.record
    def show_bar_button_overlay(self, owner, anchor, on_click):
        self.shown += 1
    def hide_bar_button_overlay(self, owner):
        self.hidden += 1

ux, uy, uw, uh = w._updater_screen_rect()
# The bottom-right pill reaches the corner, so it overlaps the flush updater.
overlap = {"x": ux + uw - 400, "y": uy + uh - 44, "width": 400, "height": 44}
fake = FakeDG(overlap)
mod._import_demiarch_gtk = lambda: fake
w._sync_bar_button_overlay()
assert fake.hidden == 1 and fake.shown == 0, (fake.hidden, fake.shown)

# A pill that stays clear of the updater is still shown above the bar.
clear = {"x": ux - 200, "y": uy + uh - 44, "width": 120, "height": 44}
fake2 = FakeDG(clear)
mod._import_demiarch_gtk = lambda: fake2
w._sync_bar_button_overlay()
assert fake2.shown == 1 and fake2.hidden == 0, (fake2.shown, fake2.hidden)

stub_dir = tempfile.mkdtemp(prefix="upd410-stub-")
stub = os.path.join(stub_dir, "demiarch")
with open(stub, "w") as fh:
    fh.write("#!/bin/sh\nsleep 1\n")
os.chmod(stub, 0o755)
w.update_cmd = [stub, "update", "--yes"]
w.update_btn.clicked()
assert w.state == "running", w.state
assert not w._closed
w._on_focus_out()
w._close_if_still_unfocused()
w._on_outside_click()
assert not w._closed, "focus-out or outside click while running must not close"
assert w.win.get_visible()

deadline = time.monotonic() + 6
while time.monotonic() < deadline and w.state == "running":
    pump(50)
assert w.state != "running", w.state
assert not w._closed, "completion must leave the window open"
assert not w.hold_open, "hold_open must reset after completion"

# Idle corner popup still dismisses on focus loss once it is no longer focused.
w.win.present()
pump(100)
# Force the unfocused path by pretending the window lost focus.
w.win.has_toplevel_focus = lambda: False
w._on_focus_out()
pump(300)
assert w._closed, "idle corner updater should still dismiss on focus-out"
print("STATE_OK", w.state)
'''
        res = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", script, UPDATER_PY],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("STATE_OK", res.stdout)

    def test_centered_focus_out_does_not_dismiss(self):
        script = r'''
import importlib.util, os, sys, tempfile, time
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="upd410-center-")
spec = importlib.util.spec_from_file_location("demiarch_updater", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Gdk, GLib, Gtk, _ = mod._import_gtk()

def pump(ms=200):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

w = mod.UpdaterWindow(anchor="center")
w.show()
pump(150)
w.win.has_toplevel_focus = lambda: False
w._on_focus_out()
w._close_if_still_unfocused()
pump(200)
assert not w._closed, "centered updater must not dismiss on focus-out"
print("CENTER_OK")
'''
        res = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", script, UPDATER_PY],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("CENTER_OK", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
