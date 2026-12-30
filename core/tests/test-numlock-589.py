#!/usr/bin/env python3
"""Num Lock defaults for the desktop and login screen, and the Keyboard toggle (#589).

All commands use a temporary HOME and mock hyprctl. For the GTK checks, run:
  xvfb-run -a python3 core/tests/test-numlock-589.py
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(TESTS)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
KEY = "input:numlock_by_default"

LUA = r"""
package.path = os.getenv("TEST_HYPR_DIR") .. "/?.lua;" .. package.path
package.preload["hardware"] = function() return {} end
local value = nil
hl = {
  config = function(c)
    if type(c) == "table" and type(c.input) == "table"
        and c.input.numlock_by_default ~= nil then
      value = c.input.numlock_by_default
    end
  end,
  gesture = function() end,
  on = function() end,
  env = function() end,
  get_config = function() return nil end,
}
dofile(os.getenv("TEST_HYPR_DIR") .. "/input.lua")
dofile(os.getenv("TEST_HYPR_DIR") .. "/user-settings.lua")
print(tostring(value))
"""


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NumLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-589-")
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.home = os.path.join(t, "home")
        self.cfg = os.path.join(self.home, ".config")
        self.bin = os.path.join(t, "bin")
        self.dest = os.path.join(t, "root")
        for d in (os.path.join(self.cfg, "demiarch"), self.bin, self.dest,
                  os.path.join(t, "tmp")):
            os.makedirs(d, exist_ok=True)
        self.json = os.path.join(self.cfg, "demiarch", "hyprland-settings.json")
        self.log = os.path.join(t, "commands.log")
        self.live = os.path.join(t, "live.json")
        self.stub("hyprctl", f"""#!/usr/bin/env python3
import os, sys
with open({self.log!r}, "a") as f:
    f.write("hyprctl " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:] == ["descriptions"] and os.path.exists({self.live!r}):
    with open({self.live!r}) as f:
        sys.stdout.write(f.read())
""")
        # Only the login-screen fixture uses sudo, and every path it changes is temporary.
        self.stub("sudo", """#!/bin/sh
[ "$1" = "-n" ] && shift
exec "$@"
""")
        for name in ("systemctl", "pkexec", "demiarch", "notify-send"):
            self.stub(name, f"""#!/bin/sh
echo "{name} forbidden" >> "{self.log}"
exit 99
""")
        self.env = {
            "HOME": self.home,
            "XDG_CONFIG_HOME": self.cfg,
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_RUNTIME_DIR": os.path.join(t, "tmp"),
            "TMPDIR": os.path.join(t, "tmp"),
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "DEMIARCH_ROOT": CORE,
            "DEMIARCH_DESTDIR": self.dest,
            "HYPRLAND_INSTANCE_SIGNATURE": "test-instance",
            "TEST_HYPR_DIR": HYPR,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
            if name in os.environ:
                self.env[name] = os.environ[name]
        self.addCleanup(self.assert_no_forbidden_commands)

    def assert_no_forbidden_commands(self):
        self.assertNotIn("forbidden", self.calls())

    def stub(self, name, text):
        path = os.path.join(self.bin, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, 0o755)

    def run_cmd(self, *args, ok=True, input=None, env=None):
        res = subprocess.run(list(args), env=env or self.env, input=input,
                             capture_output=True, text=True, timeout=30)
        if ok:
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def keyboard(self, *args, **kw):
        return self.run_cmd("bash", os.path.join(HYPR, "keyboard.sh"), *args, **kw)

    def advanced(self, *args, **kw):
        return self.run_cmd(sys.executable, os.path.join(HYPR, "hyprland-settings.py"), *args, **kw)

    def calls(self):
        if not os.path.exists(self.log):
            return ""
        with open(self.log, encoding="utf-8") as fh:
            return fh.read()

    def saved(self):
        if not os.path.exists(self.json):
            return {}
        with open(self.json, encoding="utf-8") as fh:
            return json.load(fh)

    def lua(self):
        return self.run_cmd("lua", "-", input=LUA).stdout.strip()

    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_default_save_reload_and_reset(self):
        self.assertEqual(self.lua(), "true")
        self.assertEqual(self.advanced("get", KEY).stdout.strip(), "true")
        self.assertEqual(self.keyboard("numlock").stdout.strip(),
                         "Start with Num Lock on: on (default)")

        self.keyboard("numlock", "off", "--dry-run")
        self.assertFalse(os.path.exists(self.json))
        self.assertNotIn("hyprctl reload", self.calls())

        self.advanced("set", "general:border_size", "4")
        before = self.calls().count("hyprctl reload")
        self.keyboard("numlock", "off")
        self.assertEqual(self.calls().count("hyprctl reload"), before + 1)
        self.assertEqual(self.saved(), {"general:border_size": 4, KEY: False})
        self.assertEqual(self.lua(), "false")
        self.assertEqual(self.keyboard("numlock").stdout.strip(),
                         "Start with Num Lock on: off (saved choice)")
        state = json.loads(self.keyboard("numlock", "--json").stdout)
        self.assertEqual((state["value"], state["modified"], state["default"]),
                         (False, True, True))

        dump = json.loads(self.run_cmd(sys.executable, os.path.join(HYPR, "keyboard-settings.py"),
                                       "--dump").stdout)
        self.assertIs(dump["numlock"]["value"], False)

        self.advanced("set", KEY, "true")
        self.assertIs(json.loads(self.keyboard("numlock", "--json").stdout)["value"], True)
        self.assertEqual(self.lua(), "true")

        self.keyboard("numlock", "off")
        self.keyboard("numlock", "default", "--dry-run")
        self.assertIs(self.saved()[KEY], False)
        self.keyboard("numlock", "default")
        self.assertEqual(self.saved(), {"general:border_size": 4})
        self.assertEqual(self.lua(), "true")

    def test_live_value_without_override(self):
        with open(self.live, "w", encoding="utf-8") as fh:
            json.dump([{"name": KEY, "current": False}], fh)
        state = json.loads(self.keyboard("numlock", "--json").stdout)
        self.assertIs(state["value"], False)
        self.assertIs(state["default"], True)
        self.assertFalse(os.path.exists(self.json))

    def test_invalid_commands_do_not_save(self):
        for args in (("maybe",), ("on", "off"), ("--dry-run",), ("on", "--json")):
            with self.subTest(args=args):
                self.assertNotEqual(self.keyboard("numlock", *args, ok=False).returncode, 0)
        self.assertFalse(os.path.exists(self.json))
        self.assertNotIn("hyprctl reload", self.calls())

    def test_profiles_install_shared_defaults(self):
        for profile in ("floating", "tiling"):
            path = os.path.join(CORE, "desktops", profile, "profile.conf")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            words = text.replace('"', " ").replace("=", " ").split()
            for name in ("input.lua", "user-settings.lua", "keyboard.sh",
                         "keyboard-settings.py", "common-settings.py", "hyprland-settings.py"):
                with self.subTest(profile=profile, name=name):
                    self.assertIn(f"shared/hypr/{name}:hypr/{name}", words)
        with open(os.path.join(HYPR, "hyprland.lua"), encoding="utf-8") as fh:
            main = fh.read()
        self.assertLess(main.index('require("input")'), main.index('require, "user-settings"'))

    def test_login_screen_upgrade_keeps_saved_login_settings(self):
        ly = os.path.join(self.dest, "etc", "ly", "config.ini")
        os.makedirs(os.path.dirname(ly))
        script = ('set -eu; source "$1/lib/common.sh"; source "$1/lib/state.sh"; '
                  'source "$1/lib/packages.sh"; source "$1/lib/desktop.sh"; '
                  'desktop_ly_config "$1/packages/ly/config.ini" "$2"')
        for overrides in (None, "hide_borders = true\n"):
            with self.subTest(overrides=overrides):
                with open(ly, "w", encoding="utf-8") as fh:
                    fh.write("animation = colormix\n")
                if overrides is not None:
                    with open(ly + ".demiarch-overrides", "w", encoding="utf-8") as fh:
                        fh.write(overrides)
                res = self.run_cmd("bash", "-c", script, "_", CORE, ly)
                with open(ly, encoding="utf-8") as fh:
                    content = fh.read()
                self.assertIn("numlock = true\n", content, res.stdout + res.stderr)
                if overrides is not None:
                    self.assertIn("hide_borders = true\n", content)

    def test_keyboard_window(self):
        env = dict(self.env)
        code = r"""
import json, os, sys, subprocess
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import importlib.util
spec = importlib.util.spec_from_file_location("numlock_tests", os.path.join(sys.argv[1], "test-numlock-589.py"))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
hypr = sys.argv[2]
sys.path.insert(0, hypr)
import demiarch_gtk as dg
dg.init()
from gi.repository import Gtk
km = t.load("keyboard_589", os.path.join(hypr, "keyboard-settings.py"))

def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()

def saved():
    path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)

def advanced(*args):
    subprocess.run([sys.executable, os.path.join(hypr, "hyprland-settings.py"), *args],
                   check=True, capture_output=True, text=True, timeout=10)

app = km.KeyboardSettings(dg, Gtk)
app.win.show_all()
pump()
row = app.numlock.rows[t.KEY]
sw = row["widget"]
assert sw.get_active() and sw.get_sensitive()
assert not row["reset"].get_sensitive()
assert saved() == {}

sw.emit("state-set", False)
pump()
assert saved() == {t.KEY: False}, saved()
assert not sw.get_active()
assert row["reset"].get_sensitive()

advanced("set", t.KEY, "true")
app.reload()
pump()
assert sw.get_active()

advanced("set", t.KEY, "false")
app.win.destroy()
app = km.KeyboardSettings(dg, Gtk)
app.win.show_all()
pump()
row = app.numlock.rows[t.KEY]
assert not row["widget"].get_active()

row["reset"].clicked()
pump()
assert row["widget"].get_active()
assert t.KEY not in saved()

advanced("set", "general:border_size", "3")
advanced("set", t.KEY, "false")
app.on_reset(None)
pump()
assert saved() == {"general:border_size": 3}, saved()
assert row["widget"].get_active()

advanced("reset", t.KEY)
with open(sys.argv[3], "w") as f:
    json.dump([{"name": t.KEY, "current": False}], f)
app.reload()
pump()
assert not row["widget"].get_active()

path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
os.rename(path, path + ".old")
os.symlink(path + ".old", path)
app.reload()
pump()
assert not row["widget"].get_sensitive()
app.win.destroy()
print("GUI_DONE")
"""
        if not env.get("DISPLAY") and not shutil.which("xvfb-run"):
            self.skipTest("needs a display")
        cmd = [sys.executable, "-c", code, TESTS, HYPR, self.live]
        if not env.get("DISPLAY"):
            cmd = ["xvfb-run", "-a", *cmd]
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        res = self.run_cmd(*cmd, env=env)
        self.assertIn("GUI_DONE", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
