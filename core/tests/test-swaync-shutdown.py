#!/usr/bin/env python3
"""SwayNC restarts after a crash in a live session, but not after logout or shutdown."""
import ast
import configparser
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import textwrap
import types
import unittest
from unittest import mock

CORE = Path(__file__).resolve().parent.parent
BAR = CORE / "desktops/shared/hypr/demiarch-bar.py"
DROPIN = CORE / "desktops/shared/swaync/10-demiarch-session.conf"


class FakeThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class FakeStop:
    def __init__(self):
        self.stopped = False
        self.waits = []
        self.on_wait = None

    def is_set(self):
        return self.stopped

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.on_wait:
            self.on_wait(len(self.waits))


def load_loop(namespace):
    source = BAR.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    wanted = {"_hyprland_session_alive", "_start_swaync_thread"}
    chunks = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            chunks.append(textwrap.dedent("\n".join(lines[node.lineno - 1:node.end_lineno])))
    exec(compile("\n\n".join(chunks), str(BAR), "exec"), namespace)
    return namespace


class SwayncShutdownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime = Path(self.tmp.name)
        self.instance = self.runtime / "hypr" / "test-signature"
        self.instance.mkdir(parents=True)
        self.sock = self.instance / ".socket.sock"
        self.sock2 = self.instance / ".socket2.sock"
        self.sock.touch()
        self.sock2.touch()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "HYPRLAND_INSTANCE_SIGNATURE": "test-signature",
        }

    def end_session(self):
        for path in (self.sock, self.sock2):
            if path.exists():
                path.unlink()

    def run_loop(self, on_spawn, on_wait=None, env=None):
        stop = FakeStop()
        stop.on_wait = on_wait
        spawns = []
        cleaned = []

        def spawn():
            spawns.append(len(spawns) + 1)
            if len(spawns) > 10:
                stop.stopped = True
            action = on_spawn(len(spawns))
            return types.SimpleNamespace(stdout=action or [])

        ns = {
            "os": os,
            "threading": types.SimpleNamespace(Thread=FakeThread),
            "_SWAYNC_STOP": stop,
            "spawn_swaync_watcher": spawn,
            "stop_child_process": lambda proc: cleaned.append(proc),
            "_forget_swaync_watcher": lambda proc: None,
            "parse_swaync_line": lambda line: line,
            "GLib": types.SimpleNamespace(idle_add=lambda *args: None),
        }
        load_loop(ns)
        with mock.patch.dict(os.environ, self.env if env is None else env, clear=True):
            ns["_start_swaync_thread"](types.SimpleNamespace(_apply_swaync_state=lambda st: None))
        return spawns, stop, cleaned

    def test_crash_restarts_until_session_ends(self):
        def on_spawn(n):
            if n == 2:
                raise OSError("client could not start")
            if n == 3:
                self.end_session()
            return []

        spawns, stop, cleaned = self.run_loop(on_spawn)
        self.assertEqual(len(spawns), 3)
        self.assertEqual(len(stop.waits), 2)
        self.assertEqual(len(cleaned), 3)

    def test_session_ends_during_backoff(self):
        spawns, stop, _ = self.run_loop(
            lambda n: [], on_wait=lambda count: self.end_session())
        self.assertEqual(len(spawns), 1)
        self.assertEqual(len(stop.waits), 1)

    def test_session_already_gone(self):
        self.end_session()
        spawns, stop, _ = self.run_loop(lambda n: [])
        self.assertEqual(spawns, [])
        self.assertEqual(stop.waits, [])

    def test_one_remaining_socket_keeps_session_alive(self):
        self.sock.unlink()

        def on_spawn(n):
            if n == 2:
                self.end_session()
            return []

        spawns, _, _ = self.run_loop(on_spawn)
        self.assertEqual(len(spawns), 2)

    def test_without_hyprland_environment_keeps_restarting(self):
        # The loop stops only when the bar itself stops.
        stop = FakeStop()

        def worker_stop(count):
            if count == 2:
                stop.stopped = True
        stop.on_wait = worker_stop
        spawns = []
        ns = {
            "os": os,
            "threading": types.SimpleNamespace(Thread=FakeThread),
            "_SWAYNC_STOP": stop,
            "spawn_swaync_watcher": lambda: spawns.append(1) or types.SimpleNamespace(stdout=[]),
            "stop_child_process": lambda proc: None,
            "_forget_swaync_watcher": lambda proc: None,
            "GLib": types.SimpleNamespace(idle_add=lambda *args: None),
        }
        load_loop(ns)
        with mock.patch.dict(os.environ, {}, clear=True):
            ns["_start_swaync_thread"](types.SimpleNamespace())
        self.assertEqual(len(spawns), 2)

    def dropin_status(self, env):
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read(DROPIN, encoding="utf-8")
        value = parser["Service"]["ExecCondition"]
        # systemd turns $$ into a literal $.
        self.assertNotIn("$", value.replace("$$", ""))
        argv = shlex.split(value)
        argv = [arg.replace("$$", "$") for arg in argv]
        return subprocess.run(argv, env=env, timeout=5, check=False).returncode

    def test_dropin_allows_live_session_and_skips_ended_session(self):
        self.assertEqual(self.dropin_status(self.env), 0)
        self.sock.unlink()
        self.assertEqual(self.dropin_status(self.env), 0)
        self.end_session()
        status = self.dropin_status(self.env)
        # Exit codes 1 through 254 skip the start without marking the service failed.
        self.assertTrue(1 <= status <= 254, status)
        self.assertEqual(self.dropin_status({"PATH": self.env["PATH"]}), 0)
        # A new login has a new instance and works again.
        new = self.runtime / "hypr" / "next-signature"
        new.mkdir()
        (new / ".socket.sock").touch()
        env = dict(self.env, HYPRLAND_INSTANCE_SIGNATURE="next-signature")
        self.assertEqual(self.dropin_status(env), 0)

    def test_both_profiles_install_dropin(self):
        pair = ("shared/swaync/10-demiarch-session.conf:"
                "systemd/user/swaync.service.d/10-demiarch-session.conf")
        for mode in ("floating", "tiling"):
            profile = (CORE / "desktops" / mode / "profile.conf").read_text(encoding="utf-8")
            lines = [line for line in profile.splitlines() if line.startswith("links=")]
            self.assertEqual(len(lines), 1)
            self.assertIn(pair, lines[0][len('links="'):].rstrip('"').split())
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read(DROPIN, encoding="utf-8")
        # The packaged Restart=on-failure policy is left unchanged.
        self.assertFalse(parser.has_option("Service", "Restart"))


if __name__ == "__main__":
    unittest.main()
