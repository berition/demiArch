#!/usr/bin/env python3
"""SwayNC restarts after a crash in a live session, but not after logout or shutdown."""
import ast
import configparser
import os
from pathlib import Path
import shlex
import socket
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

    def listen(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(16)
        self.addCleanup(sock.close)
        return sock

    def dropin_status(self, env):
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read(DROPIN, encoding="utf-8")
        value = parser["Service"]["ExecCondition"]
        # systemd turns $$ into a literal $.
        self.assertNotIn("$", value.replace("$$", ""))
        home = self.runtime / "home"
        (home / ".config/swaync").mkdir(parents=True, exist_ok=True)
        link = home / ".config/swaync/demiarch-session-live.py"
        if not link.is_symlink():
            link.symlink_to(CORE / "desktops/shared/swaync/session-live.py")
        argv = shlex.split(value.replace("%h", str(home)))
        argv = [arg.replace("$$", "$") for arg in argv]
        return subprocess.run(argv, env=env, timeout=5, check=False).returncode

    def test_dropin_allows_live_session_and_skips_ended_session(self):
        self.listen(self.sock)
        self.assertEqual(self.dropin_status(self.env), 0)
        self.sock.unlink()
        self.listen(self.sock2)
        self.assertEqual(self.dropin_status(self.env), 0)
        self.end_session()
        status = self.dropin_status(self.env)
        # Exit codes 1 through 254 skip the start without marking the service failed.
        self.assertTrue(1 <= status <= 254, status)
        self.assertEqual(self.dropin_status({"PATH": self.env["PATH"]}), 0)
        # A new login has a new instance and works again.
        new = self.runtime / "hypr" / "next-signature"
        self.listen(new / ".socket.sock")
        env = dict(self.env, HYPRLAND_INSTANCE_SIGNATURE="next-signature")
        self.assertEqual(self.dropin_status(env), 0)

    def test_dropin_passes_with_stale_signature_and_another_live_instance(self):
        # The old instance left a socket file behind, but nothing accepts connections on it.
        for path in (self.sock, self.sock2):
            path.unlink()
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(self.sock))
        stale.close()
        self.listen(self.runtime / "hypr" / "new-login" / ".socket.sock")
        self.assertEqual(self.dropin_status(self.env), 0)
        # The same holds when the user manager has no signature at all.
        env = dict(self.env)
        del env["HYPRLAND_INSTANCE_SIGNATURE"]
        self.assertEqual(self.dropin_status(env), 0)

    def test_dropin_skips_when_no_instance_is_live(self):
        self.end_session()
        status = self.dropin_status(self.env)
        self.assertTrue(1 <= status <= 254, status)
        # Leftover socket files from exited compositors are not live.
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(self.sock))
        stale.close()
        other = self.runtime / "hypr" / "other-ended"
        other.mkdir()
        (other / ".socket2.sock").touch()
        status = self.dropin_status(self.env)
        self.assertTrue(1 <= status <= 254, status)

    def test_both_profiles_install_dropin(self):
        pair = ("shared/swaync/10-demiarch-session.conf:"
                "systemd/user/swaync.service.d/10-demiarch-session.conf")
        helper = "shared/swaync/session-live.py:swaync/demiarch-session-live.py"
        for mode in ("floating", "tiling"):
            profile = (CORE / "desktops" / mode / "profile.conf").read_text(encoding="utf-8")
            lines = [line for line in profile.splitlines() if line.startswith("links=")]
            self.assertEqual(len(lines), 1)
            self.assertIn(pair, lines[0][len('links="'):].rstrip('"').split())
            self.assertIn(helper, lines[0][len('links="'):].rstrip('"').split())
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read(DROPIN, encoding="utf-8")
        # The packaged Restart=on-failure policy is left unchanged.
        self.assertFalse(parser.has_option("Service", "Restart"))


class SwayncDropinReloadTest(unittest.TestCase):
    """Linking the profile reloads the desktop account's systemd user manager."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.home = self.work / "home"
        self.home.mkdir()
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.log = self.work / "log"
        self.write_tool("systemctl", """#!/bin/sh
if [ -L "$HOME/.config/systemd/user/swaync.service.d/10-demiarch-session.conf" ]; then
  linked=linked
else
  linked=missing
fi
echo "systemctl $* $linked home=$HOME runtime=$XDG_RUNTIME_DIR bus=$DBUS_SESSION_BUS_ADDRESS" >> "$TEST_LOG"
echo "systemctl output"
echo "systemctl error" >&2
exit "$TEST_SYSTEMCTL_STATUS"
""")
        self.write_tool("runuser", """#!/bin/sh
echo "runuser $1 $2" >> "$TEST_LOG"
shift 3
exec "$@"
""")
        self.write_tool("id", """#!/bin/sh
if [ "$1" = "-u" ] && [ "$2" = "desktop" ]; then echo 4242; else exec /usr/bin/id "$@"; fi
""")
        self.env = {
            "PATH": str(self.bin) + ":/usr/bin:/bin",
            "HOME": str(self.home),
            "TEST_LOG": str(self.log),
            "TEST_SYSTEMCTL_STATUS": "0",
            "DEMIARCH_ROOT": str(CORE),
            "XDG_RUNTIME_DIR": str(self.work / "run"),
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(self.work / "run/bus"),
        }

    def write_tool(self, name, content):
        path = self.bin / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def extract(self, name):
        source = (CORE / "lib/desktop.sh").read_text(encoding="utf-8")
        start = source.index("\n" + name + "() {") + 1
        end = source.index("\n}\n", start) + 3
        return source[start:end]

    def deploy(self, root=False):
        reload_fn = self.extract("desktop_reload_user_systemd")
        if root:
            reload_fn = reload_fn.replace("$EUID", "0")
        script = "\n".join([
            "set -euo pipefail",
            'die() { echo "$*" >&2; exit 1; }',
            'config_home() { printf "%s" "$HOME"; }',
            'config_user() { printf desktop; }',
            'desktop_profile_links() { sed -n \'s/^links="//p\' "$DEMIARCH_ROOT/desktops/$1/profile.conf" | tr -d \'"\'; }',
            'managed_link() { mkdir -p "$(dirname "$2")"; ln -sfn "$1" "$2"; }',
            reload_fn,
            self.extract("desktop_link_profile"),
            "desktop_link_profile floating",
        ])
        return subprocess.run(["bash", "-c", script], env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=20, check=False)

    def entries(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def test_reloads_after_linking_and_on_later_updates(self):
        expected = (f"systemctl --user daemon-reload linked home={self.home} "
                    f"runtime={self.env['XDG_RUNTIME_DIR']} "
                    f"bus={self.env['DBUS_SESSION_BUS_ADDRESS']}")
        for _ in range(2):
            # The drop-in is a symlink, so a later update can change it without relinking.
            result = self.deploy()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
        self.assertEqual(self.entries(), [expected, expected])

    def test_root_reloads_as_desktop_user(self):
        self.env["XDG_RUNTIME_DIR"] = "/run/user/0"
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/user/0/bus"
        result = self.deploy(root=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.entries(), [
            "runuser -u desktop",
            f"systemctl --user daemon-reload linked home={self.home} "
            "runtime=/run/user/4242 bus=unix:path=/run/user/4242/bus",
        ])

    def test_missing_user_bus_does_not_fail(self):
        self.env["TEST_SYSTEMCTL_STATUS"] = "1"
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(result.stderr, "")

    def test_dry_run_does_not_reload(self):
        self.env["DEMIARCH_DRY_RUN"] = "1"
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.entries(), [])


if __name__ == "__main__":
    unittest.main()
