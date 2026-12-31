#!/usr/bin/env python3
"""Local assistant launcher, Settings Hub, CLI and python-mcp opt-in (#610, part 3)."""
import getpass
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
os.environ["DEMIARCH_NO_GTK"] = "1"
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops" / "shared" / "hypr"

spec = importlib.util.spec_from_file_location("demiarch_launcher_entries", HYPR / "app-launcher.py")
launcher = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = launcher
spec.loader.exec_module(launcher)

PACMAN = r'''#!/usr/bin/env bash
op=$1
shift
case "$op" in
  -Q)
    [[ $1 == -- ]] && shift
    grep -qxF -- "$1" "$STUB/installed"
    ;;
  -T)
    for pkg in "$@"; do
      grep -qxF -- "$pkg" "$STUB/installed" || printf '%s\n' "$pkg"
    done
    exit 0
    ;;
  -S|-R)
    for pkg in "$@"; do
      [[ $pkg == -* ]] && continue
      if [[ $op == -S ]]; then
        printf 'install %s\n' "$pkg" >> "$STUB/log"
        [[ -f $STUB/fail && $pkg == python-mcp ]] && exit 1
        printf '%s\n' "$pkg" >> "$STUB/installed"
      else
        printf 'remove %s\n' "$pkg" >> "$STUB/log"
        grep -vxF -- "$pkg" "$STUB/installed" > "$STUB/installed.new" || true
        mv "$STUB/installed.new" "$STUB/installed"
      fi
    done
    ;;
  *) exit 0 ;;
esac
'''

PYTHON = r'''#!/usr/bin/env bash
for arg in "$@"; do
  case "$arg" in
    */desktops/shared/hypr/assistant.py)
      printf '%s\n' "$arg" >> "$STUB/launched"
      exit 0
      ;;
  esac
  case "$arg" in
    */desktops/shared/hypr/settings-window.py)
      printf '%s\n' "$@" >> "$STUB/settings-opened"
      exit 0
      ;;
  esac
  case "$arg" in
    */desktops/shared/hypr/apps-settings.py)
      printf '%s\n' "$@" >> "$STUB/apps-opened"
      exit 0
      ;;
  esac
done
exec "$REAL_PYTHON" "$@"
'''


NOTIFY = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB"] + "/notifications", "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print(os.environ.get("NOTIFY_ANSWER", "turn-on"))
"""


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="demiarch-assistant-entries-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.home = self.work / "home"
        self.bin = self.work / "bin"
        for directory in (self.home / ".config", self.home / "run", self.bin,
                          self.work / "dest/etc/demiarch", self.work / "dest/var/lib/demiarch"):
            directory.mkdir(parents=True, exist_ok=True)
        (self.home / "run").chmod(0o700)
        (self.bin / "demiarch").symlink_to(CORE / "bin" / "demiarch")
        stubs = {
            "pacman": PACMAN,
            "sudo": '#!/usr/bin/env bash\nwhile [[ $1 == -* ]]; do shift; done\nexec "$@"\n',
            "systemctl": "#!/usr/bin/env bash\nexit 1\n",
            "hyprctl": "#!/usr/bin/env bash\nexit 0\n",
            "pkill": "#!/usr/bin/env bash\nexit 1\n",
            "python3": PYTHON,
            "notify-send": NOTIFY,
        }
        for name, content in stubs.items():
            path = self.bin / name
            path.write_text(content)
            path.chmod(0o755)
        (self.work / "installed").write_text("")
        (self.work / "log").write_text("")
        user = getpass.getuser()
        self.env = {
            "HOME": str(self.home),
            "USER": user,
            "DEMIARCH_USER": user,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_RUNTIME_DIR": str(self.home / "run"),
            "DEMIARCH_DESTDIR": str(self.work / "dest"),
            "STUB": str(self.work),
            "REAL_PYTHON": sys.executable,
            "PYTHONDONTWRITEBYTECODE": "1",
            "DEMIARCH_NO_GTK": "1",
            "LANG": "C.UTF-8",
        }
        self.apps_dir = self.home / ".local/share/applications"
        self.entry = self.apps_dir / "demiarch-local-assistant.desktop"
        self.flag = self.home / ".config/demiarch/local-assistant"
        self.record = self.work / "dest/var/lib/demiarch/local-assistant.installed"

    def run_cmd(self, *args, ok=True, extra=None):
        env = dict(self.env)
        env.update(extra or {})
        result = subprocess.run([str(a) for a in args], env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        if ok and result.returncode != 0:
            self.fail(f"{args} exited {result.returncode}\n{result.stdout}\n{result.stderr}")
        return result

    def apps(self, action, *args, **kwargs):
        return self.run_cmd("bash", CORE / "bin/demiarch", "apps", "assistant", action, *args, **kwargs)

    def library(self, script):
        source = '''set -euo pipefail
for lib in common hardware packages state desktop; do
  source "$DEMIARCH_ROOT/lib/$lib.sh"
done
source "$DEMIARCH_ROOT/lib/assistant.sh"
'''
        return self.run_cmd("bash", "-c", source + script, extra={"DEMIARCH_ROOT": str(CORE)})

    def installs(self):
        return (self.work / "log").read_text().splitlines()

    def launcher_entries(self):
        apps = launcher.discover_apps([str(self.apps_dir)], env=self.env, which_fn=lambda _: "/bin/true")
        return [app.desktop_id for app in apps if "assistant" in app.desktop_id]

    def hub(self):
        out = self.run_cmd("bash", HYPR / "settings.sh", "list").stdout
        return [line.split("\t")[0] for line in out.splitlines()]

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.02)
        self.fail("Timed out waiting for the assistant notification")

    def routes(self):
        lua = shutil.which("lua") or shutil.which("lua5.4")
        self.assertIsNotNone(lua, "lua is required")
        cfg = self.home / ".config/hypr"
        cfg.mkdir(exist_ok=True)
        binds = cfg / "binds.lua"
        if not binds.is_symlink():
            binds.symlink_to(HYPR / "binds.lua")
            for ident in ("settings.sh", "menu-helper.sh"):
                (cfg / ident).symlink_to(HYPR / ident)
        script = r"""
local bound = {}
local function node()
 return setmetatable({}, {
   __index=function(_, k) if k == "exec_cmd" then return function(c) return c end end return node() end,
   __call=function() return "" end})
end
hl = {dsp=node(), config=function() end}
function hl.bind(key, action, opts) bound[#bound+1] = {key, action} end
dofile(arg[1])
for _, b in ipairs(bound) do
 if b[1] == "SUPER + SHIFT + SPACE" then print(b[2]) end
end
"""
        result = subprocess.run([lua, "-", str(binds)], input=script, env=self.env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        bound = result.stdout.splitlines()
        self.assertEqual(len(bound), 1)
        apps = launcher.discover_apps([str(self.apps_dir)], env=self.env,
                                      which_fn=lambda _: str(self.bin / "demiarch"))
        entries = [a for a in apps if a.desktop_id == "demiarch-local-assistant.desktop"]
        self.assertEqual(len(entries), 1)
        return {
            "keybind": ["/bin/sh", "-c", bound[0]],
            "launcher": launcher.expand_exec_command(entries[0]),
            "cli": [str(CORE / "bin/demiarch"), "assistant"],
            "hub": ["bash", str(HYPR / "settings.sh"), "launch", "assistant"],
        }

    def assert_entries_present(self):
        self.assertEqual(os.readlink(self.entry),
                         str(CORE / "packages/local-assistant/demiarch-local-assistant.desktop"))
        self.assertEqual(self.launcher_entries(), ["demiarch-local-assistant.desktop"])
        self.assertIn("assistant", self.hub())

    def test_entries_remain_across_enable_disable_and_uninstall(self):
        dry = self.library("DEMIARCH_DRY_RUN=1 desktop_link_settings_apps")
        self.assertFalse(self.entry.is_symlink(), dry.stdout)
        self.library("desktop_link_settings_apps")
        self.assertFalse(self.flag.exists())
        self.assert_entries_present()
        self.apps("on")
        self.assertTrue(self.flag.is_file())
        self.assert_entries_present()
        self.apps("off")
        self.assertFalse(self.flag.exists())
        self.assert_entries_present()
        self.apps("on")
        self.apps("uninstall", "--yes")
        self.assert_entries_present()

    def test_all_routes_open_chat_when_enabled(self):
        self.library("desktop_link_settings_apps")
        self.apps("on")
        routes = self.routes()
        hub = routes.pop("hub")
        for name, argv in routes.items():
            with self.subTest(route=name):
                (self.work / "launched").unlink(missing_ok=True)
                self.run_cmd(*argv)
                launched = (self.work / "launched").read_text().splitlines()
                self.assertEqual([Path(p).resolve() for p in launched], [HYPR / "assistant.py"])
        # The Settings registry entry opens the Apps page of the Settings window (#706).
        (self.work / "settings-opened").unlink(missing_ok=True)
        (self.work / "launched").unlink(missing_ok=True)
        self.run_cmd(*hub)
        opened = (self.work / "settings-opened").read_text().splitlines()
        self.assertEqual(Path(opened[0]).resolve(), HYPR / "settings-window.py")
        self.assertEqual(opened[1:], ["assistant"])
        self.assertFalse((self.work / "launched").exists())
        self.assertFalse((self.work / "notifications").exists())

    def test_all_routes_offer_apps_when_disabled(self):
        self.library("desktop_link_settings_apps")
        routes = self.routes()
        hub = routes.pop("hub")
        for name, argv in routes.items():
            with self.subTest(route=name):
                for filename in ("notifications", "apps-opened"):
                    (self.work / filename).unlink(missing_ok=True)
                self.run_cmd(*argv, extra={"NOTIFY_ANSWER": "turn-on"})
                self.wait_for(lambda: (self.work / "apps-opened").exists()
                              and (self.work / "apps-opened").stat().st_size > 0)
                notices = [json.loads(line) for line in
                           (self.work / "notifications").read_text().splitlines()]
                self.assertEqual(len(notices), 1)
                self.assertIn("turn-on=Turn on", notices[0])
                self.assertIn("--wait", notices[0])
                self.assertIn("Local assistant is off", notices[0])
                opened = (self.work / "apps-opened").read_text().splitlines()
                self.assertEqual(Path(opened[0]).resolve(), HYPR / "apps-settings.py")
                self.assertEqual(opened[1:], ["--focus", "assistant"])
                self.assertFalse((self.work / "launched").exists())
                self.assertFalse(self.flag.exists())
        # The Settings registry entry opens the Apps page even while the assistant is off.
        for filename in ("notifications", "apps-opened", "settings-opened", "launched"):
            (self.work / filename).unlink(missing_ok=True)
        self.run_cmd(*hub)
        opened = (self.work / "settings-opened").read_text().splitlines()
        self.assertEqual(Path(opened[0]).resolve(), HYPR / "settings-window.py")
        self.assertEqual(opened[1:], ["assistant"])
        self.assertFalse((self.work / "notifications").exists())
        self.assertFalse((self.work / "launched").exists())

    def test_dismissed_notification_opens_nothing(self):
        self.run_cmd("bash", HYPR / "assistant-launch.sh", "--notify-off",
                     extra={"NOTIFY_ANSWER": ""})
        self.assertTrue((self.work / "notifications").exists())
        self.assertFalse((self.work / "apps-opened").exists())
        self.assertFalse((self.work / "launched").exists())

    def test_cli_help_and_unknown_arguments(self):
        cli = ("bash", CORE / "bin/demiarch", "assistant")
        self.assertIn("demiarch assistant", self.run_cmd(*cli, "--help").stdout)
        self.assertEqual(self.run_cmd(*cli, "unexpected", ok=False).returncode, 2)
        self.assertIn("demiarch assistant", self.run_cmd("bash", CORE / "bin/demiarch", "help").stdout)

    def test_apps_deep_link_scrolls_to_assistant_card(self):
        import types
        spec2 = importlib.util.spec_from_file_location("demiarch_apps_deep_link", HYPR / "apps-settings.py")
        module = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(module)
        app = mock.Mock()
        dg = mock.Mock()
        gtk = mock.Mock()
        gi = types.ModuleType("gi")
        repository = types.ModuleType("gi.repository")
        repository.GLib = mock.Mock()
        repository.Gtk = gtk
        gi.repository = repository
        with mock.patch.dict(sys.modules, {"gi": gi, "gi.repository": repository, "demiarch_gtk": dg}), \
             mock.patch.object(module, "AppsSettings", return_value=app), \
             mock.patch.object(sys, "path", list(sys.path)):
            self.assertEqual(module.main(["apps-settings.py", "--focus", "assistant"]), 0)
            app.scroll_widget_into_view.assert_called_once_with(
                app.assistant_entry, focus=app.assistant_switch)
            app.reset_mock()
            self.assertEqual(module.main(["apps-settings.py"]), 0)
            app.scroll_widget_into_view.assert_not_called()
        self.assertEqual(self.run_cmd(sys.executable, "-B", HYPR / "apps-settings.py",
                                      "--focus", "unknown", ok=False).returncode, 2)

    def test_python_mcp_installed_once_when_missing(self):
        self.library("desktop_local_assistant_setup")
        self.assertEqual(self.installs(), [])
        self.assertFalse(self.entry.is_symlink())

        self.apps("on", "--dry-run")
        self.assertEqual(self.installs(), [])
        self.assertFalse(self.entry.is_symlink())

        self.apps("on")
        self.assertEqual(self.installs().count("install python-mcp"), 1)
        self.assertIn("python-mcp", self.record.read_text().splitlines())
        self.apps("on")
        self.assertEqual(self.installs().count("install python-mcp"), 1)

    def test_existing_python_mcp_is_not_installed_or_removed(self):
        (self.work / "installed").write_text("ollama\nollama-cuda\nollama-rocm\npython-mcp\n")
        self.apps("on")
        self.assertNotIn("install python-mcp", self.installs())
        self.apps("uninstall", "--yes")
        self.assertNotIn("remove python-mcp", self.installs())
        self.assertIn("python-mcp", (self.work / "installed").read_text().splitlines())

    def test_python_mcp_failure_does_not_fail_opt_in(self):
        self.library("desktop_link_settings_apps")
        (self.work / "fail").touch()
        result = self.apps("on")
        self.assertIn("could not install python-mcp", result.stderr)
        self.assertTrue(self.flag.is_file())
        self.assertTrue(self.entry.is_symlink())
        self.assertNotIn("python-mcp", self.record.read_text().splitlines())
        self.assertIn("assistant", self.hub())

    def test_skip_packages(self):
        self.apps("on", extra={"DEMIARCH_SKIP_PACKAGES": "1"})
        self.assertEqual(self.installs(), [])
        self.apps("off")


if __name__ == "__main__":
    unittest.main(verbosity=2)
