#!/usr/bin/env python3
"""Installer app choices for key bindings and terminal fallback (#596, stage 2).
Uses a temporary home and mocked applications; no display is needed."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
DESKTOPS = CORE / "desktops"
SHARED = DESKTOPS / "shared"
HYPR = SHARED / "hypr"
HELPER = HYPR / "app-open.sh"
APPS = [
    "ghostty", "kitty", "alacritty", "foot", "wezterm", "xterm", "konsole",
    "gnome-terminal", "xfce4-terminal", "terminator", "urxvt", "st",
    "x-terminal-emulator", "brave-origin", "google-chrome", "firefox",
    "nautilus", "thunar",
]
DEFAULTS = ["ghostty", "kitty", "alacritty", "brave-origin", "google-chrome",
            "firefox", "nautilus", "thunar"]

LUA_PROBE = r'''
local bindings = {}
local function stub(name)
  return setmetatable({}, {
    __index = function(_, k) return stub(name .. "." .. k) end,
    __call = function(_, ...) return { call = name, args = { ... } } end,
  })
end
hl = setmetatable({}, {
  __index = function(_, k)
    if k == "bind" then
      return function(key, dispatcher) bindings[key] = dispatcher end
    elseif k == "exec_cmd" then
      return function(command) return { command = command } end
    elseif k == "get_config" or k == "on" then
      return function() return nil end
    end
    return stub("hl." .. k)
  end,
})
hl.dsp = setmetatable({
  exec_cmd = function(command) return { command = command } end,
}, { __index = function(_, k) return stub("hl.dsp." .. k) end })

local home = os.getenv("HOME")
local mode = arg[1]
package.path = home .. "/.config/hypr/?.lua;" .. package.path
dofile(home .. "/.config/hypr/binds.lua")
dofile(home .. "/.config/hypr/" .. mode .. "-mode.lua")
for _, key in ipairs({ "SUPER + T", "SUPER + Return", "SUPER + slash",
                       "SUPER + W", "SUPER + B", "SUPER + D" }) do
  local b = bindings[key]
  print(key .. "\t" .. tostring(b and b.command or "missing"))
end
'''


class AppChoiceLaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.TemporaryDirectory()
        cls.system = Path(cls.base.name) / "system"
        cls.system.mkdir()
        for directory in ("/usr/bin", "/bin"):
            for entry in Path(directory).iterdir():
                dest = cls.system / entry.name
                if entry.name not in APPS and not dest.exists() and entry.is_file():
                    dest.symlink_to(entry)

    @classmethod
    def tearDownClass(cls):
        cls.base.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "launches.jsonl"
        config = self.home / ".config" / "hypr"
        config.mkdir(parents=True)
        (self.home / ".local" / "state" / "demiarch").mkdir(parents=True)
        for entry in HYPR.iterdir():
            (config / entry.name).symlink_to(entry)
        for mode in ("floating", "tiling"):
            (config / f"{mode}-mode.lua").symlink_to(DESKTOPS / mode / "mode.lua")
        (config / "cheatsheet.txt").write_text("keys\n")
        self.choices = self.home / ".local" / "state" / "demiarch" / "app-choices"
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{self.system}",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_RUNTIME_DIR": str(self.root),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_DATA_DIRS": str(self.root / "share"),
            "DEMIARCH_UPDATER_TERMINAL": "1",
            "MOCK_LOG": str(self.log),
            "LC_ALL": "C.UTF-8",
        }
        self.install(DEFAULTS)

    def tearDown(self):
        self.tmp.cleanup()

    def executable(self, path, body):
        path.write_text("#!" + shutil.which("bash") + "\n" + body)
        path.chmod(0o755)

    def install(self, apps):
        for app in APPS:
            path = self.bin / app
            if path.exists():
                path.unlink()
        for app in apps:
            path = self.bin / app
            path.write_text(
                "#!" + shutil.which("python3") + "\n"
                "import json, os, sys\n"
                "with open(os.environ['MOCK_LOG'], 'a') as f:\n"
                f"    f.write(json.dumps([{app!r}] + sys.argv[1:]) + '\\n')\n"
            )
            path.chmod(0o755)

    def choose(self, text):
        self.choices.write_text(text)

    def run_cmd(self, args, **kwargs):
        return subprocess.run([str(a) for a in args], env=self.env, text=True,
                              capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                              **kwargs)

    def launches(self):
        if not self.log.exists():
            return []
        result = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.log.unlink()
        return result

    def bindings(self, mode):
        if not shutil.which("lua"):
            self.skipTest("lua is not installed")
        probe = self.root / "probe.lua"
        probe.write_text(LUA_PROBE)
        result = self.run_cmd(["lua", probe, mode])
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("\t", 1) for line in result.stdout.splitlines())

    def press(self, command):
        result = self.run_cmd(["/bin/sh", "-c", command])
        self.assertEqual(result.returncode, 0, result.stderr)
        launched = self.launches()
        self.assertEqual(len(launched), 1, (command, launched))
        return launched[0]

    def test_no_saved_choices_keeps_default_apps_in_both_modes(self):
        launcher = f"{self.home}/.config/hypr/app-open.sh --keybind "
        sheet = f"{launcher}terminal --class=org.demiarch.float -e less {self.home}/.config/hypr/cheatsheet.txt"
        expected = {
            "SUPER + T": launcher + "terminal",
            "SUPER + Return": launcher + "terminal",
            "SUPER + slash": sheet,
            "SUPER + W": launcher + "browser",
            "SUPER + B": launcher + "browser",
            "SUPER + D": launcher + "files",
        }
        for mode in ("floating", "tiling"):
            with self.subTest(mode=mode):
                bindings = self.bindings(mode)
                self.assertEqual(bindings, expected)
                self.assertEqual(self.press(bindings["SUPER + T"]), ["ghostty"])
                self.assertEqual(self.press(bindings["SUPER + B"]), ["brave-origin", "--new-window"])
                self.assertEqual(self.press(bindings["SUPER + D"]), ["nautilus"])
                self.assertEqual(
                    self.press(bindings["SUPER + slash"]),
                    ["ghostty", "--class=org.demiarch.float", "-e", "less",
                     f"{self.home}/.config/hypr/cheatsheet.txt"])
        for category, app in (("browser", ["brave-origin", "--new-window"]),
                              ("files", ["nautilus"]), ("terminal", ["ghostty"])):
            self.assertEqual(self.run_cmd([HELPER, category]).returncode, 0)
            self.assertEqual(self.launches(), [app])

    def check_chosen(self, browser, command):
        self.choose(f"browser={browser}\nterminal=kitty\nfiles=thunar\n")
        for mode in ("floating", "tiling"):
            with self.subTest(mode=mode, browser=browser):
                b = self.bindings(mode)
                for key in ("SUPER + T", "SUPER + Return"):
                    self.assertEqual(self.press(b[key]), ["kitty"])
                self.assertEqual(
                    self.press(b["SUPER + slash"]),
                    ["kitty", "--class=org.demiarch.float", "less",
                     f"{self.home}/.config/hypr/cheatsheet.txt"])
                for key in ("SUPER + W", "SUPER + B"):
                    self.assertEqual(self.press(b[key]), [command, "--new-window"])
                self.assertEqual(self.press(b["SUPER + D"]), ["thunar"])

    def test_chosen_apps_in_both_modes(self):
        self.check_chosen("firefox", "firefox")
        self.check_chosen("chrome", "google-chrome")

    def test_partial_choice_keeps_other_default_apps(self):
        self.choose("files=thunar\n")
        for mode in ("floating", "tiling"):
            b = self.bindings(mode)
            self.assertEqual(self.press(b["SUPER + T"]), ["ghostty"])
            self.assertEqual(self.press(b["SUPER + W"]), ["brave-origin", "--new-window"])
            self.assertEqual(self.press(b["SUPER + D"]), ["thunar"])

    def test_choices_changed_after_loading_apply_without_reloading(self):
        # No hyprctl call is needed: the bindings loaded at startup read the file on each press.
        self.executable(self.bin / "hyprctl", "exit 1\n")
        terminal = f"{self.home}/.config/hypr/cheatsheet.txt"
        for mode in ("floating", "tiling"):
            with self.subTest(mode=mode):
                self.choices.unlink(missing_ok=True)
                b = self.bindings(mode)
                self.assertEqual(self.press(b["SUPER + D"]), ["nautilus"])
                self.choose("browser=firefox\nterminal=kitty\nfiles=thunar\n")
                self.assertEqual(self.press(b["SUPER + D"]), ["thunar"])
                for key in ("SUPER + T", "SUPER + Return"):
                    self.assertEqual(self.press(b[key]), ["kitty"])
                self.assertEqual(self.press(b["SUPER + slash"]),
                                 ["kitty", "--class=org.demiarch.float", "less", terminal])
                for key in ("SUPER + W", "SUPER + B"):
                    self.assertEqual(self.press(b[key]), ["firefox", "--new-window"])
                self.choose("browser=chrome\nterminal=ghostty\nfiles=nautilus\n")
                self.assertEqual(self.press(b["SUPER + D"]), ["nautilus"])
                self.assertEqual(self.press(b["SUPER + T"]), ["ghostty"])
                self.assertEqual(self.press(b["SUPER + B"]), ["google-chrome", "--new-window"])
                self.choose("files=thunar\n")
                self.assertEqual(self.press(b["SUPER + D"]), ["thunar"])
                self.choices.unlink()
                self.assertEqual(self.press(b["SUPER + D"]), ["nautilus"])

    def test_empty_category_opens_app_drawer(self):
        launcher = self.home / ".config" / "hypr" / "launcher.sh"
        launcher.unlink()
        self.executable(launcher, 'echo launcher >> "$HOME/drawer"\n')
        self.choose("browser=none\nterminal=none\nfiles=none\n")
        for mode in ("floating", "tiling"):
            b = self.bindings(mode)
            for key in ("SUPER + T", "SUPER + W", "SUPER + D"):
                result = self.run_cmd(["/bin/sh", "-c", b[key]])
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "drawer").read_text().splitlines(), ["launcher"] * 6)
        self.assertEqual(self.launches(), [])

    def terminal(self, *args):
        result = self.run_cmd([HELPER, "terminal", *args])
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.launches()

    def test_missing_ghostty_falls_back_to_kitty(self):
        self.install(["kitty", "alacritty"])
        self.assertEqual(self.terminal("-e", "less", "a b"), [["kitty", "less", "a b"]])
        self.choose("terminal=kitty\n")
        self.install(["ghostty", "alacritty"])
        self.assertEqual(self.terminal(), [["ghostty"]])

    def test_missing_ghostty_and_kitty_use_another_terminal(self):
        self.install(["alacritty", "foot"])
        self.assertEqual(
            self.terminal("--class=org.demiarch.float", "--title=Update", "-e", "echo", "hi"),
            [["alacritty", "--class=org.demiarch.float", "--title=Update", "-e", "echo", "hi"]])
        self.install(["foot"])
        self.assertEqual(self.terminal("-e", "echo", "hi"), [["foot", "echo", "hi"]])
        self.install(["wezterm"])
        self.assertEqual(self.terminal("-e", "echo", "hi"),
                         [["wezterm", "start", "--", "echo", "hi"]])
        self.choose("terminal=kitty\n")
        self.assertEqual(self.run_cmd([HELPER, "resolve", "terminal"]).stdout.strip(), "wezterm")
        self.install([])
        self.assertNotEqual(self.run_cmd([HELPER, "resolve", "terminal"]).returncode, 0)

    def test_invalid_or_missing_browser_and_files_use_defaults(self):
        self.choose("browser=$(touch " + str(self.root / "bad") + ")\nfiles=unknown\n")
        self.assertEqual(self.run_cmd([HELPER, "--dry-run", "browser"]).stdout.strip(),
                         "brave-origin --new-window")
        self.choose("browser=firefox\nfiles=thunar\n")
        self.install(["brave-origin", "nautilus", "ghostty"])
        status = self.run_cmd([HELPER, "status"])
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("browser: brave-origin --new-window", status.stdout)
        self.assertIn("files: nautilus", status.stdout)
        self.assertIn("terminal: ghostty", status.stdout)
        self.assertFalse((self.root / "bad").exists())

    def test_helper_is_linked_by_both_profiles(self):
        self.assertTrue(os.access(HELPER, os.X_OK))
        for mode in ("floating", "tiling"):
            links = (DESKTOPS / mode / "profile.conf").read_text().split()
            self.assertIn("shared/hypr/app-open.sh:hypr/app-open.sh", links)

    def channel_save(self):
        source = (HYPR / "channel.sh").read_text()
        functions = []
        for name in ("save",):
            match = re.search(r"(?ms)^" + name + r"\(\) \{\n.*?^}\n", source)
            self.assertIsNotNone(match)
            functions.append(match.group(0))
        script = (
            'set -uo pipefail\nhere=$1\ndemiarch=demiarch\n'
            'can_write_state() { return 1; }\n'
            'current() { echo staging; }\n'
            'follows() { echo latest; }\n'
            'notify() { echo "$*" >&2; }\n'
            + "".join(functions) + "\nsave staging\n"
        )
        return self.run_cmd(["bash", "-c", script, "channel", HYPR])

    def test_desktop_tools_use_chosen_terminal_and_fallbacks(self):
        self.executable(self.bin / "tte", "exit 0\n")
        self.executable(self.bin / "pgrep", "exit 1\n")
        self.executable(self.bin / "pkill", "exit 0\n")
        self.executable(self.bin / "sleep", "exit 0\n")
        self.executable(self.bin / "notify-send", "exit 0\n")
        self.executable(self.bin / "hyprctl", r'''
case "$*" in
  "monitors -j") echo '[{"name":"DP-1","focused":true}]' ;;
  "activewindow -j") echo '{"class":"other"}' ;;
  clients*) echo '[]' ;;
esac
case "$*" in
  *exec_cmd*) printf '%s\n' "$*" >> "$HOME/hyprctl" ;;
esac
exit 0
''')
        apps = self.home / ".local" / "share" / "applications"
        apps.mkdir(parents=True)
        self.executable(self.bin / "terminal-tool", "exit 0\n")
        (apps / "tool.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Tool\n"
            "Exec=terminal-tool words\nTerminal=true\n")

        cases = [
            (None, ["ghostty", "kitty", "foot"], "ghostty"),
            ("terminal=kitty\n", ["ghostty", "kitty", "foot"], "kitty"),
            (None, ["kitty", "foot"], "kitty"),
            (None, ["foot"], "foot"),
        ]
        for choice, installed, expected in cases:
            with self.subTest(choice=choice, installed=installed):
                if choice:
                    self.choose(choice)
                elif self.choices.exists():
                    self.choices.unlink()
                self.install(installed)

                result = self.run_cmd(["bash", self.home / ".config/hypr/settings.sh",
                                       "launch", "keys"])
                self.assertEqual(result.returncode, 0, result.stderr)
                launched = self.launches()
                self.assertEqual([x[0] for x in launched], [expected], result.stderr)
                self.assertEqual(launched[0][-1], f"{self.home}/.config/hypr/cheatsheet.txt")

                result = self.channel_save()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([x[0] for x in self.launches()], [expected], result.stderr)

                result = self.run_cmd(["bash", SHARED / "waybar" / "updates.sh", "update"])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([x[0] for x in self.launches()], [expected], result.stderr)

                result = self.run_cmd(["python3", HYPR / "startup-settings.py",
                                       "--app", "tool.desktop"])
                self.assertEqual(result.returncode, 0, result.stderr)
                command = shlex.split(result.stdout.rstrip("\n").split("\t")[-1])
                self.assertEqual(command[0], expected, result.stdout + result.stderr)
                self.assertEqual(command[-2:], ["terminal-tool", "words"])

                hyprlog = self.home / "hyprctl"
                hyprlog.unlink(missing_ok=True)
                result = self.run_cmd(["bash", HYPR / "screensaver.sh", "preview"])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(hyprlog.exists(), result.stdout + result.stderr)
                line = hyprlog.read_text().splitlines()[0]
                match = re.search(r'exec_cmd\(\\?"(.*)\\?"\)', line)
                self.assertIsNotNone(match, line)
                command = shlex.split(match.group(1))
                self.assertEqual(command[0], expected, line)
                cls = "--app-id=org.demiarch.screensaver" if expected == "foot" \
                    else "--class=org.demiarch.screensaver"
                self.assertIn(cls, command)
                self.assertEqual(command[-2:], [str(HYPR / "screensaver.sh"), "run"])


    def dry_terminal(self, *args):
        return self.run_cmd([HELPER, "--dry-run", "terminal", *args])

    def test_class_request_skips_terminals_that_cannot_set_a_class(self):
        screensaver = ["--class=org.demiarch.screensaver", "-e", "screensaver.sh", "run"]
        floating = ["--class=org.demiarch.float", "-e", "less", "keys"]
        capable = {
            "ghostty": "--class=org.demiarch.screensaver",
            "kitty": "--class=org.demiarch.screensaver",
            "alacritty": "--class=org.demiarch.screensaver",
            "foot": "--app-id=org.demiarch.screensaver",
            "wezterm": "--class=org.demiarch.screensaver",
            "xterm": "-class",
            "xfce4-terminal": "--class=org.demiarch.screensaver",
            "urxvt": "-class",
            "st": "-c",
        }
        for app, flag in capable.items():
            with self.subTest(app=app):
                self.install([app])
                result = self.dry_terminal(*screensaver)
                self.assertEqual(result.returncode, 0, result.stderr)
                words = shlex.split(result.stdout)
                self.assertEqual(words[0], app, result.stdout)
                if flag in ("-class", "-c"):
                    self.assertIn(flag, words, result.stdout)
                    self.assertEqual(words[words.index(flag) + 1], "org.demiarch.screensaver")
                else:
                    self.assertIn(flag, words, result.stdout)

        incapable = ["konsole", "gnome-terminal", "terminator", "x-terminal-emulator"]
        for app in incapable:
            with self.subTest(skipped=app):
                self.install([app, "st"])
                result = self.dry_terminal(*floating)
                self.assertEqual(result.returncode, 0, result.stderr)
                words = shlex.split(result.stdout)
                self.assertEqual(words[0], "st", result.stdout)
                self.assertEqual(words[words.index("-c") + 1], "org.demiarch.float")

                self.install([app])
                result = self.dry_terminal(*screensaver)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout, "")
                self.assertEqual(
                    result.stderr.strip(),
                    "app-open.sh: no installed terminal can set the window class")
                launched = self.run_cmd([HELPER, "terminal", *screensaver])
                self.assertNotEqual(launched.returncode, 0)
                self.assertEqual(self.launches(), [])

        # Without a class, those terminals are still used.
        self.install(["konsole"])
        result = self.dry_terminal("-e", "echo", "hi")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(shlex.split(result.stdout)[0], "konsole")


if __name__ == "__main__":
    unittest.main(verbosity=2)
