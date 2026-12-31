#!/usr/bin/env python3
"""Local assistant launcher, Settings Hub, CLI and python-mcp opt-in (#610, part 3)."""
import getpass
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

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
done
exec "$REAL_PYTHON" "$@"
'''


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

    def test_entries_follow_enable_disable_and_uninstall(self):
        self.library("desktop_link_settings_apps")
        self.assertFalse(self.entry.is_symlink())
        self.assertEqual(self.launcher_entries(), [])
        self.assertNotIn("assistant", self.hub())

        self.apps("on")
        self.assertTrue(self.flag.is_file())
        self.assertEqual(os.readlink(self.entry),
                         str(CORE / "packages/local-assistant/demiarch-local-assistant.desktop"))
        self.assertEqual(self.launcher_entries(), ["demiarch-local-assistant.desktop"])
        self.assertIn("Exec=demiarch assistant", self.entry.read_text())
        self.assertIn("assistant", self.hub())

        self.apps("off")
        self.assertFalse(self.entry.is_symlink())
        self.assertFalse(self.flag.exists())
        self.assertEqual(self.launcher_entries(), [])
        self.assertNotIn("assistant", self.hub())
        refused = self.run_cmd("bash", HYPR / "settings.sh", "launch", "assistant", ok=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertFalse((self.work / "launched").exists())

        self.apps("on")
        self.assertTrue(self.entry.is_symlink())
        self.apps("uninstall", "--yes")
        self.assertFalse(self.entry.is_symlink())
        self.assertNotIn("assistant", self.hub())

    def test_cli_and_hub_open_the_same_window_only_when_enabled(self):
        cli = ("bash", CORE / "bin/demiarch", "assistant")
        disabled = self.run_cmd(*cli, ok=False)
        self.assertNotEqual(disabled.returncode, 0)
        self.assertIn("turned off", disabled.stderr)
        self.assertFalse((self.work / "launched").exists())
        self.assertIn("demiarch assistant", self.run_cmd(*cli, "--help").stdout)
        self.assertEqual(self.run_cmd(*cli, "unexpected", ok=False).returncode, 2)
        self.assertIn("demiarch assistant", self.run_cmd("bash", CORE / "bin/demiarch", "help").stdout)

        self.apps("on")
        self.run_cmd(*cli)
        self.run_cmd("bash", HYPR / "settings.sh", "launch", "assistant")
        launched = (self.work / "launched").read_text().splitlines()
        self.assertEqual([Path(p).resolve() for p in launched], [HYPR / "assistant.py"] * 2)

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
        (self.work / "fail").touch()
        result = self.apps("on")
        self.assertIn("could not install python-mcp", result.stderr)
        self.assertTrue(self.flag.is_file())
        self.assertTrue(self.entry.is_symlink())
        self.assertNotIn("python-mcp", self.record.read_text().splitlines())
        self.assertIn("assistant", self.hub())

    def test_skip_packages_and_unrelated_desktop_entry(self):
        self.apps("on", extra={"DEMIARCH_SKIP_PACKAGES": "1"})
        self.assertEqual(self.installs(), [])
        self.apps("off")
        self.entry.write_text("personal entry\n")
        self.apps("off")
        self.assertEqual(self.entry.read_text(), "personal entry\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
