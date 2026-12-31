#!/usr/bin/env python3
"""Real-process double-launch tests for atomic bar panel claims."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

TESTS = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.normpath(os.path.join(TESTS, "..", "desktops", "shared", "hypr"))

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


class BarPanelClaimTests(unittest.TestCase):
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
        self.env = os.environ.copy()
        self.env["GDK_BACKEND"] = "x11"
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
