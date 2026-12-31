#!/usr/bin/env python3
"""Timed-out bluetoothctl calls must not leave processes behind."""
import importlib.util
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HYPR = os.path.join(ROOT, "core", "desktops", "shared", "hypr")


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HYPR, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bt = load("bluetooth_app", "bluetooth.py")
bar = load("demiarch_bar", "demiarch-bar.py")

FAKE = r'''#!/usr/bin/env python3
import os, select, signal, subprocess, sys, time
pidfile = os.environ["FAKE_BT_PIDS"]
mode = os.environ.get("FAKE_BT_MODE", "sleep")
if os.environ.get("FAKE_BT_IGNORE_TERM") == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
ready, _, _ = select.select([sys.stdin], [], [], 0.3)
stdin_eof = bool(ready) and sys.stdin.read(1) == ""
with open(pidfile, "a", encoding="utf-8") as fh:
    fh.write(f"{os.getpid()} {os.getpgrp()} stdin_eof={stdin_eof}\n")
if mode == "grandchild":
    subprocess.Popen([sys.executable, "-c",
        "import os,signal,sys,time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "open(sys.argv[1],'a').write(f'{os.getpid()} {os.getpgrp()} grandchild\\n')\n"
        "time.sleep(120)\n", pidfile])
if mode == "exit":
    print("Controller AA:BB:CC:DD:EE:FF")
    print("\tPowered: yes")
    sys.exit(0)
time.sleep(120)
'''


def live_members(pgids):
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="utf-8") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if int(fields[2]) in pgids and fields[0] != "Z":
            found.append(int(entry))
    return found


class TimeoutOrphanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        from unittest import mock
        sysfs = os.path.join(self.tmp.name, "bluetooth-sysfs")
        os.makedirs(os.path.join(sysfs, "hci0"))
        patcher = mock.patch.dict(os.environ, {"DEMIARCH_BLUETOOTH_SYSFS": sysfs})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.pids = os.path.join(self.tmp.name, "pids")
        self.fake = os.path.join(self.tmp.name, "bluetoothctl")
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE)
        os.chmod(self.fake, os.stat(self.fake).st_mode | stat.S_IEXEC)
        self.bin = os.path.join(self.tmp.name, "bin")
        os.mkdir(self.bin)
        os.symlink(self.fake, os.path.join(self.bin, "bluetoothctl"))
        self.groups = set()

    def tearDown(self):
        for pgid in self.groups:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def recorded(self):
        if not os.path.exists(self.pids):
            return []
        with open(self.pids, encoding="utf-8") as fh:
            rows = [line.split() for line in fh if line.strip()]
        for row in rows:
            self.groups.add(int(row[1]))
        return rows

    def assert_gone(self):
        rows = self.recorded()
        self.assertTrue(rows, "fake bluetoothctl never started")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and live_members(self.groups):
            time.sleep(0.05)
        self.assertEqual(live_members(self.groups), [])
        return rows

    def env(self, **values):
        return {"FAKE_BT_PIDS": self.pids, **values}

    def test_run_ctl_timeout_kills_sleeping_child(self):
        os.environ.update(self.env(FAKE_BT_MODE="sleep"))
        start = time.monotonic()
        rc, _, err = bt.run_ctl(["show"], ctl=self.fake, timeout=0.5)
        self.assertEqual((rc, err), (124, "bluetoothctl timed out"))
        self.assertLess(time.monotonic() - start, 4)
        rows = self.assert_gone()
        self.assertEqual(len(rows), 1)
        self.assertNotEqual(int(rows[0][1]), os.getpgrp())

    def test_run_ctl_timeout_kills_grandchild_that_ignores_sigterm(self):
        os.environ.update(self.env(FAKE_BT_MODE="grandchild", FAKE_BT_IGNORE_TERM="1"))
        rc, _, err = bt.run_ctl(["show"], ctl=self.fake, timeout=0.8)
        self.assertEqual((rc, err), (124, "bluetoothctl timed out"))
        rows = self.assert_gone()
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row[1] for row in rows}), 1)

    def test_run_ctl_stdin_is_closed_not_inherited(self):
        os.environ.update(self.env(FAKE_BT_MODE="exit"))
        rc, out, _ = bt.run_ctl(["show"], ctl=self.fake, timeout=5)
        self.assertEqual(rc, 0)
        self.assertIn("Powered: yes", out)
        self.assertIn("stdin_eof=True", " ".join(self.recorded()[0]))

    def test_pairing_session_stop_kills_group(self):
        os.environ.update(self.env(FAKE_BT_MODE="grandchild"))
        proc = subprocess.Popen(
            [self.fake, "--agent", "auto"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(self.recorded()) < 2:
            time.sleep(0.05)
        bt.stop_process_group(proc, grace=0.3)
        self.assertIsNotNone(proc.poll())
        self.assert_gone()
        proc.stdin.close()
        proc.stdout.close()

    def test_pairing_session_uses_process_group(self):
        os.environ.update(self.env(FAKE_BT_MODE="sleep"))
        with open(bt.__file__, encoding="utf-8") as fh:
            source = fh.read()
        session = source[source.index("def _pair_session("):source.index("def pair_device(")]
        self.assertIn("start_new_session=True", session)
        self.assertIn("stop_process_group(proc)", session)

    def test_bar_status_timeout_kills_sleeping_child_and_grandchild(self):
        for mode in ("sleep", "grandchild"):
            with self.subTest(mode=mode):
                if os.path.exists(self.pids):
                    os.remove(self.pids)
                self.groups.clear()
                old_path = os.environ.get("PATH", "")
                os.environ.update(self.env(FAKE_BT_MODE=mode))
                os.environ["PATH"] = self.bin + os.pathsep + old_path
                try:
                    start = time.monotonic()
                    status = bar.read_bluetooth_status()
                    self.assertLess(time.monotonic() - start, 8)
                finally:
                    os.environ["PATH"] = old_path
                self.assertEqual(status["powered"], False)
                self.assert_gone()


    def wait_count(self, count):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if len(self.recorded()) >= count:
                return
            time.sleep(0.03)
        self.fail("fake bluetoothctl did not start")

    def test_close_mid_query_stops_child_and_allows_replacement(self):
        import types
        from unittest import mock

        def window():
            win = bt.BluetoothWindow.__new__(bt.BluetoothWindow)
            win.closed = False
            win.busy = False
            win.GLib = types.SimpleNamespace(idle_add=lambda *args: None)
            win.win = types.SimpleNamespace(set_status=lambda *args, **kwargs: None)
            return win

        with mock.patch.dict(os.environ, self.env(FAKE_BT_MODE="sleep", BLUETOOTHCTL_BIN=self.fake)):
            first = window()
            second = window()
            try:
                first.refresh()
                self.wait_count(1)
                first._on_destroy()
                self.assert_gone()

                def late_query():
                    bt._ctl_context.window = first
                    bt.run_ctl(["devices"], ctl=self.fake, timeout=5)

                thread = threading.Thread(target=late_query, daemon=True)
                thread.start()
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(len(self.recorded()), 1)

                second.refresh()
                self.wait_count(2)
                new_group = int(self.recorded()[1][1])
                first._on_destroy()
                self.assertTrue(live_members({new_group}))
                second._on_destroy()
                self.assert_gone()
            finally:
                first._on_destroy()
                second._on_destroy()

    def test_signals_and_exit_stop_active_query(self):
        code = r"""
import importlib.util, os, sys, time, types
spec = importlib.util.spec_from_file_location("bluetooth_child", sys.argv[1])
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)
dg = types.ModuleType("demiarch_gtk")
dg.PANEL_CLASS = dg.APP_CLASS = "test"
dg.init = lambda *args: None
gi = types.ModuleType("gi")
repo = types.ModuleType("gi.repository")
repo.GLib = types.SimpleNamespace(idle_add=lambda *args: None)
repo.Gtk = types.SimpleNamespace(main=lambda: time.sleep(20))
gi.repository = repo
sys.modules.update({"demiarch_gtk": dg, "gi": gi, "gi.repository": repo})

def init(self, dg, Gtk, GLib, anchor=None, host=None):
    self.closed = False
    self.busy = False
    self.GLib = GLib
    self.win = types.SimpleNamespace(set_status=lambda *args, **kwargs: None)
    self.refresh()

bt.BluetoothWindow.__init__ = init
bt.BluetoothWindow.show_all = lambda self: None
if sys.argv[2] == "exit":
    def quit_when_started():
        deadline = time.time() + 5
        while not os.path.exists(os.environ["FAKE_BT_PIDS"]) and time.time() < deadline:
            time.sleep(0.03)
    repo.Gtk.main = quit_when_started
sys.exit(bt.run_gui())
"""
        for action in ("SIGTERM", "SIGINT", "exit"):
            with self.subTest(action=action):
                if os.path.exists(self.pids):
                    os.remove(self.pids)
                env = dict(os.environ)
                env.update(self.env(FAKE_BT_MODE="sleep", BLUETOOTHCTL_BIN=self.fake))
                proc = subprocess.Popen(
                    [sys.executable, "-B", "-c", code, os.path.join(HYPR, "bluetooth.py"), action],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    if action != "exit":
                        self.wait_count(1)
                        proc.send_signal(getattr(signal, action))
                    out, err = proc.communicate(timeout=8)
                    expected = 0 if action == "exit" else 128 + int(getattr(signal, action))
                    self.assertEqual(proc.returncode, expected, out + err)
                    self.assert_gone()
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.communicate()

if __name__ == "__main__":
    unittest.main(verbosity=2)
