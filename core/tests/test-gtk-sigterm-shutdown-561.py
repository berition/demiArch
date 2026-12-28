#!/usr/bin/env python3
"""GTK3 daemons exit promptly on SIGTERM (#561).

Checks the shared install_shutdown_signals() helper in demiarch_gtk.py:
- idle in Gtk.main() with no events: SIGTERM runs the graceful shutdown and exits quickly;
- main thread blocked outside the loop: SIGTERM still ends the process within the grace
  window instead of hanging until systemd's stop timeout;
- other signals such as SIGUSR1 do not trigger shutdown;
- the audited GTK3 processes use the helper, and desktop-context-menu.py no longer calls
  GLibUnix.signal_add (missing on some PyGObject versions).

GTK checks run under xvfb-run. Nothing here runs in a live systemd or Hyprland session.
"""
import os
from pathlib import Path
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
WAYBAR = os.path.join(CORE, "desktops", "shared", "waybar")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_561_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_561_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


CHILD = textwrap.dedent(
    '''
    import os, sys, signal, time
    sys.path.insert(0, sys.argv[1])
    marker = sys.argv[3]
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
    import demiarch_gtk as dg

    def cleanup():
        with open(marker, "w") as fh:
            fh.write("cleanup\\n")
        Gtk.main_quit()

    dg.install_shutdown_signals(on_shutdown=cleanup, grace_seconds=1.5, quit_loop=False)
    signal.signal(signal.SIGUSR1, lambda *a: print("usr1", flush=True))
    win = Gtk.Window()
    win.show_all()

    mode = sys.argv[2]
    if mode == "blocked":
        def block():
            print("blocking", flush=True)
            time.sleep(60)
            return False
        GLib.timeout_add(300, block)
    print("ready", flush=True)
    Gtk.main()
    print("loop-exited", flush=True)
    '''
)


class ShutdownSignals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gtk-sigterm-561-")
        self.marker = os.path.join(self.tmp, "cleanup")
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        for proc in self.procs:
            if proc.stdout is not None:
                proc.stdout.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, mode):
        proc = subprocess.Popen(
            [sys.executable, "-c", CHILD, HYPR, mode, self.marker],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.procs.append(proc)
        deadline = time.monotonic() + 10
        lines = []
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            lines.append(line)
            if line.startswith("ready"):
                break
        self.assertTrue(any(l.startswith("ready") for l in lines), "".join(lines))
        if mode == "blocked":
            # Let the timeout callback enter the blocking sleep.
            time.sleep(0.8)
        else:
            time.sleep(0.3)
        return proc

    def wait_exit(self, proc, timeout):
        start = time.monotonic()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        return time.monotonic() - start

    def test_idle_sigterm_runs_cleanup_and_exits(self):
        proc = self.start("idle")
        proc.send_signal(signal.SIGTERM)
        elapsed = self.wait_exit(proc, 2.0)
        self.assertIsNotNone(elapsed, "idle GTK process did not exit within 2 s of SIGTERM")
        self.assertLess(elapsed, 2.0)
        self.assertTrue(os.path.exists(self.marker), "graceful shutdown callback did not run")
        out = proc.stdout.read()
        self.assertIn("loop-exited", out)

    def test_blocked_sigterm_exits_within_grace(self):
        proc = self.start("blocked")
        proc.send_signal(signal.SIGTERM)
        elapsed = self.wait_exit(proc, 3.5)
        self.assertIsNotNone(elapsed, "blocked GTK process hung after SIGTERM")
        self.assertLess(elapsed, 3.5)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)

    def test_sigusr1_does_not_shut_down(self):
        proc = self.start("idle")
        proc.send_signal(signal.SIGUSR1)
        time.sleep(2.5)
        self.assertIsNone(proc.poll(), "SIGUSR1 shut the process down")
        self.assertFalse(os.path.exists(self.marker))
        proc.send_signal(signal.SIGTERM)
        elapsed = self.wait_exit(proc, 2.0)
        self.assertIsNotNone(elapsed, "SIGTERM after SIGUSR1 did not exit")

    def test_sigint_exits_when_blocked(self):
        proc = self.start("blocked")
        proc.send_signal(signal.SIGINT)
        elapsed = self.wait_exit(proc, 3.5)
        self.assertIsNotNone(elapsed, "blocked GTK process hung after SIGINT")
        self.assertEqual(proc.returncode, 128 + signal.SIGINT)


class Wiring(unittest.TestCase):
    FILES = {
        "demiarch-bar.py": HYPR,
        "desktop-context-menu.py": HYPR,
        "app-launcher.py": HYPR,
        "calendar-panel.py": HYPR,
        "demiarch_menu.py": HYPR,
        "magic-lamp.py": HYPR,
        "loading.py": HYPR,
        "displays.py": HYPR,
        "demiarch-updater.py": HYPR,
        "appmenu.py": WAYBAR,
    }

    def test_helper_exists(self):
        text = Path(HYPR, "demiarch_gtk.py").read_text(encoding="utf-8")
        self.assertIn("def install_shutdown_signals(", text)
        self.assertIn("os._exit(", text)

    def test_audited_scripts_use_helper(self):
        for name, folder in self.FILES.items():
            with self.subTest(name=name):
                text = Path(folder, name).read_text(encoding="utf-8")
                self.assertIn("install_shutdown_signals(", text)

    def test_desktop_context_menu_avoids_missing_glibunix_signal_add(self):
        text = Path(HYPR, "desktop-context-menu.py").read_text(encoding="utf-8")
        code = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("GLibUnix.signal_add", code)
        self.assertNotIn("unix_signal_add", code)
        self.assertNotIn("unix_signal_add(GLib.PRIORITY_HIGH, sig, on_stop)", text)

    def test_bar_keeps_reload_signals(self):
        text = Path(HYPR, "demiarch-bar.py").read_text(encoding="utf-8")
        self.assertIn("unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_toggle_signal)", text)
        self.assertIn("unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, self._on_reload_signal)", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
