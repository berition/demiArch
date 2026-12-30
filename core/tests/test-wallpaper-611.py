#!/usr/bin/env python3
"""Wallpaper restore after a monitor reconnects (demiArch #611).

Offline: temporary HOME, mocked hyprctl, mpvpaper, swaybg, matugen and notify-send, and a
fake Hyprland event socket. Nothing touches the host session.

  python3 core/tests/test-wallpaper-611.py
"""
import json
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
WALLPAPER = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "wallpaper.sh")
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "desktops", "shared", "wallpapers",
                           "demiarch-default.jpg")

RENDERER = '''#!/usr/bin/env bash
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$MOCK_LOG"
while :; do /bin/sleep 60; done
'''
MATUGEN = '''#!/usr/bin/env bash
printf 'matugen %s\\n' "$*" >> "$MOCK_LOG"
'''
NOTIFY = '''#!/usr/bin/env bash
exit 0
'''
# hyprctl mock: monitors and layers come from JSON files the test writes.
HYPRCTL = '''#!/usr/bin/env bash
printf 'hyprctl %s\\n' "$*" >> "$MOCK_LOG"
args="$*"
case "$args" in
  "-j monitors") cat "$MOCK_STATE/monitors.json" ;;
  "-j layers")   cat "$MOCK_STATE/layers.json" ;;
  monitors)      printf 'Monitor DP-1 (ID 0):\\n' ;;
esac
'''


def write_exec(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


def layer(namespace):
    return {"address": "0x1", "x": 0, "y": 0, "w": 3840, "h": 2160, "alpha": 1.0,
            "namespace": namespace, "pid": 1}


class Wallpaper611(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wp611-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.bin = os.path.join(self.tmp, "bin")
        self.mock = os.path.join(self.tmp, "mock")
        self.run = os.path.join(self.tmp, "run")
        self.state = os.path.join(self.home, ".local", "state", "demiarch")
        for d in (self.lib, self.bin, self.mock, self.run, self.state,
                  os.path.join(self.home, ".config", "hypr", "wallpapers")):
            os.makedirs(d, exist_ok=True)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr", "wallpapers",
                                              "demiarch-default.jpg"))
        self.video = os.path.join(self.lib, "loop.mov")
        with open(self.video, "wb") as fh:
            fh.write(b"video")
        self.picture = os.path.join(self.lib, "still.png")
        with open(self.picture, "wb") as fh:
            fh.write(b"png")
        for name, text in (("mpvpaper", RENDERER), ("swaybg", RENDERER), ("matugen", MATUGEN),
                           ("notify-send", NOTIFY), ("hyprctl", HYPRCTL)):
            write_exec(os.path.join(self.bin, name), text)
        self.log = os.path.join(self.mock, "log")
        self.sig = "test611"
        os.makedirs(os.path.join(self.run, "hypr", self.sig))
        self.env = dict(os.environ)
        self.env.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_PICTURES_DIR": os.path.join(self.home, "Pictures"),
            "XDG_RUNTIME_DIR": self.run,
            "HYPRLAND_INSTANCE_SIGNATURE": self.sig,
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "WALLPAPER_NO_SYSTEMD": "1",
            "MOCK_LOG": self.log,
            "MOCK_STATE": self.mock,
        })
        self.env.pop("WALLPAPER_DIR", None)
        self.procs = []
        self.set_monitors(["DP-1"])
        self.set_current(self.video)
        # Rotation state that a restore must leave alone.
        self.queue = os.path.join(self.state, "wallpapers-rotation.queue")
        with open(self.queue, "w") as fh:
            fh.write("keep\n")

    def tearDown(self):
        for p in self.procs:
            p.kill()
            p.wait()
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", self.bin + "/"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def set_monitors(self, names, disabled=()):
        data = [{"name": n, "disabled": n in disabled} for n in names]
        with open(os.path.join(self.mock, "monitors.json"), "w") as fh:
            json.dump(data, fh)

    def set_layers(self, per_monitor):
        data = {name: {"levels": {"0": [layer(ns) for ns in names], "1": [], "2": [], "3": []}}
                for name, names in per_monitor.items()}
        with open(os.path.join(self.mock, "layers.json"), "w") as fh:
            json.dump(data, fh)

    def set_current(self, path):
        with open(os.path.join(self.state, "wallpaper-current"), "w") as fh:
            fh.write(path + "\n")

    def current(self):
        with open(os.path.join(self.state, "wallpaper-current")) as fh:
            return fh.read().strip()

    def log_lines(self, prefix):
        try:
            with open(self.log) as fh:
                return [line.strip() for line in fh if line.startswith(prefix)]
        except FileNotFoundError:
            return []

    def start_renderer(self, name):
        p = subprocess.Popen([os.path.join(self.bin, name)], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        time.sleep(0.2)
        return p

    def run_wp(self, *args, timeout=30):
        return subprocess.run(["bash", WALLPAPER, *args], env=self.env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_for(self, predicate, seconds=8):
        end = time.time() + seconds
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.1)
        return predicate()

    def assert_rotation_untouched(self):
        with open(self.queue) as fh:
            self.assertEqual(fh.read(), "keep\n")
        queues = [f for f in os.listdir(self.state) if f.endswith((".queue", ".last"))]
        self.assertEqual(queues, ["wallpapers-rotation.queue"])

    # tests
    def test_restore_restarts_video_when_process_alive_but_surface_missing(self):
        old = self.start_renderer("mpvpaper")
        self.set_layers({"DP-1": ["demiarch-bar"]})
        res = self.run_wp("restore")
        self.assertEqual(res.returncode, 0, res.stderr)
        starts = self.log_lines("mpvpaper ")
        self.assertEqual(len(starts), 2, starts)  # the leftover one and the restarted one
        self.assertEqual(starts[-1], "mpvpaper -p -o no-audio loop quiet ALL " + self.video)
        self.assertTrue(self.wait_for(lambda: old.poll() is not None),
                        "the mpvpaper that lost its surface is still running")
        self.assertEqual(self.current(), self.video)
        self.assertEqual(self.log_lines("matugen"), [])
        self.assert_rotation_untouched()

    def test_restore_does_nothing_while_wallpaper_surface_is_mapped(self):
        self.start_renderer("mpvpaper")
        self.set_layers({"DP-1": ["mpvpaper"]})
        res = self.run_wp("restore")
        self.assertEqual(res.returncode, 0, res.stderr)
        time.sleep(0.5)
        self.assertEqual(len(self.log_lines("mpvpaper ")), 1)
        self.set_layers({"DP-1": ["wallpaper"]})
        self.run_wp("restore")
        time.sleep(0.5)
        self.assertEqual(len(self.log_lines("mpvpaper ")), 1)
        self.assertEqual(self.log_lines("swaybg "), [])

    def test_restore_checks_every_enabled_monitor(self):
        self.set_monitors(["DP-1", "HDMI-A-1", "DP-2"], disabled=("DP-2",))
        self.set_layers({"DP-1": ["mpvpaper"], "HDMI-A-1": []})
        self.run_wp("restore")
        self.assertEqual(len(self.log_lines("mpvpaper ")), 1)
        # A disabled monitor without a surface does not count.
        with open(self.log, "w"):
            pass
        self.set_layers({"DP-1": ["mpvpaper"], "HDMI-A-1": ["mpvpaper"], "DP-2": []})
        self.run_wp("restore")
        time.sleep(0.5)
        self.assertEqual(self.log_lines("mpvpaper "), [])

    def test_restore_picture_uses_swaybg_and_default_when_current_is_gone(self):
        self.set_current(self.picture)
        self.set_layers({"DP-1": []})
        self.run_wp("restore")
        self.assertEqual(self.log_lines("swaybg "), ["swaybg -m fill -i " + self.picture])
        os.remove(self.picture)
        with open(self.log, "w"):
            pass
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", self.bin + "/swaybg"])
        time.sleep(0.3)
        self.run_wp("restore")
        default = os.path.join(self.home, ".config", "hypr", "wallpapers", "demiarch-default.jpg")
        self.assertEqual(self.log_lines("swaybg "), ["swaybg -m fill -i " + default])

    def test_restore_skips_when_layers_cannot_be_read(self):
        with open(os.path.join(self.mock, "layers.json"), "w") as fh:
            fh.write("not json")
        self.run_wp("restore")
        time.sleep(0.5)
        self.assertEqual(self.log_lines("mpvpaper "), [])

    def test_watch_restores_after_monitor_added_event(self):
        self.start_renderer("mpvpaper")
        self.set_layers({"DP-1": []})
        path = os.path.join(self.run, "hypr", self.sig, ".socket2.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(2)
        watcher = subprocess.Popen(["bash", WALLPAPER, "watch"], env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(watcher)
        server.settimeout(10)
        conn, _ = server.accept()
        try:
            conn.sendall(b"workspace>>2\nmonitorremoved>>DP-1\n")
            time.sleep(2.5)
            self.assertEqual(len(self.log_lines("mpvpaper ")), 1,
                             "only monitor-added events restore the wallpaper")
            conn.sendall(b"monitoradded>>DP-1\nmonitoraddedv2>>0,DP-1,Test\n")
            self.assertTrue(self.wait_for(lambda: len(self.log_lines("mpvpaper ")) == 2),
                            self.log_lines("mpvpaper "))
            time.sleep(2.0)
            self.assertEqual(len(self.log_lines("mpvpaper ")), 2, "one restart per reconnect")
            self.assertEqual(self.log_lines("mpvpaper ")[-1],
                             "mpvpaper -p -o no-audio loop quiet ALL " + self.video)
            # A second watcher exits instead of restoring twice.
            second = subprocess.run(["bash", WALLPAPER, "watch"], env=self.env, timeout=10)
            self.assertEqual(second.returncode, 0)
            self.assertIsNone(watcher.poll())
        finally:
            conn.close()
            server.close()
        self.assertTrue(self.wait_for(lambda: watcher.poll() is not None),
                        "the watcher stops when Hyprland closes the event socket")
        self.assertEqual(self.current(), self.video)
        self.assert_rotation_untouched()

    def test_video_wallpaper_starts_mpvpaper_quiet(self):
        self.set_layers({"DP-1": ["mpvpaper"]})
        res = self.run_wp("set", self.video)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("mpvpaper -p -o no-audio loop quiet ALL " + self.video,
                      self.log_lines("mpvpaper "))


if __name__ == "__main__":
    unittest.main(verbosity=2)
