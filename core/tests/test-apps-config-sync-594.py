#!/usr/bin/env python3
"""Bundled app config sync (demiArch #594): "demiarch apps sync" and the Sync config button.

Checks that a replaced config is backed up first to a new timestamped folder that never
overwrites an earlier backup, that the backup location is reported, that the CLI dry run
lists what would be backed up and replaced without changing anything, that the CLI refuses
to replace without confirmation, and that the Apps window asks before replacing anything.

Runs against a temporary DEMIARCH_DESTDIR with a stub pacman and a temporary HOME, so
nothing touches the host. The GTK checks need a display (xvfb-run -a).

  xvfb-run -a python3 core/tests/test-apps-config-sync-594.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
DEMIARCH = os.path.join(CORE, "bin", "demiarch")
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
NVIM_SRC = os.path.join(CORE, "packages", "nvim", "config")
BTOP_SRC = os.path.join(CORE, "desktops", "shared", "btop", "btop.conf")

PACMAN = r'''#!/usr/bin/env bash
# Stub pacman: installed packages are listed in $STUB_INSTALLED.
case @@1@@ in
  -Q)
    shift; [[ @@1@@ == -- ]] && shift
    rc=0
    for p in "@@AT@@"; do grep -qx -- "$p" "$STUB_INSTALLED" 2>/dev/null || rc=1; done
    exit $rc ;;
esac
exit 0
'''
PACMAN = PACMAN.replace("@@1@@", "$" + "{1:-}").replace("@@AT@@", "$@")

STAMP = re.compile(r"backups/\d{8}-\d{6}(-\d+)?/")


def tree(path):
    """Relative paths and contents under path, to compare before and after."""
    out = {}
    if os.path.isfile(path) or os.path.islink(path):
        with open(path, "rb") as fh:
            return {"": fh.read()}
    if not os.path.isdir(path):
        return None
    for base, dirs, files in os.walk(path):
        for name in dirs + files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, path)
            if os.path.islink(full):
                out[rel] = "link:" + os.readlink(full)
            elif os.path.isfile(full):
                with open(full, "rb") as fh:
                    out[rel] = fh.read()
            else:
                out[rel] = "dir"
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="apps594-")
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        for d in (os.path.join(self.root, "etc", "demiarch"), self.home, self.bin):
            os.makedirs(d, exist_ok=True)
        self.installed = os.path.join(self.tmp, "installed")
        with open(self.installed, "w", encoding="utf-8") as fh:
            fh.write("btop\nneovim\n")
        pacman = os.path.join(self.bin, "pacman")
        with open(pacman, "w", encoding="utf-8") as fh:
            fh.write(PACMAN)
        os.chmod(pacman, 0o755)
        self.env = dict(os.environ)
        self.env.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "DEMIARCH_DESTDIR": self.root,
            "STUB_INSTALLED": self.installed,
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
        })
        self.nvim = os.path.join(self.home, ".config", "nvim")
        self.btop = os.path.join(self.home, ".config", "btop", "btop.conf")
        self.backups = os.path.join(self.home, ".local", "state", "demiarch", "backups")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def apps(self, *args):
        return subprocess.run([DEMIARCH, "apps", *args], env=self.env, capture_output=True,
                              text=True, timeout=80, stdin=subprocess.DEVNULL)

    def own_nvim(self, text="-- my own config\n"):
        os.makedirs(self.nvim, exist_ok=True)
        with open(os.path.join(self.nvim, "init.lua"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def backup_copies(self, rel):
        found = []
        if os.path.isdir(self.backups):
            for stamp in sorted(os.listdir(self.backups)):
                path = os.path.join(self.backups, stamp, rel)
                if os.path.exists(path):
                    found.append(path)
        return found


class CliTests(Base):
    def test_status_marks_apps_with_bundled_configs(self):
        res = self.apps("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        flags = {a["id"]: a["bundled_config"] for a in json.loads(res.stdout)["apps"]}
        self.assertEqual({k for k, v in flags.items() if v}, {"nvim", "btop"})

    def test_dry_run_lists_backup_and_replace_and_changes_nothing(self):
        self.own_nvim()
        before = tree(self.nvim)
        res = self.apps("sync", "nvim", "--dry-run")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("would back up " + self.nvim, res.stdout)
        self.assertIn("would replace " + self.nvim, res.stdout)
        self.assertRegex(res.stdout, STAMP)
        self.assertEqual(tree(self.nvim), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_sync_backs_up_then_replaces_and_reports_location(self):
        self.own_nvim()
        before = tree(self.nvim)
        res = self.apps("sync", "neovim", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(tree(self.nvim), tree(NVIM_SRC))
        copies = self.backup_copies(".config/nvim")
        self.assertEqual(len(copies), 1)
        self.assertEqual(tree(copies[0]), before)
        self.assertIn(copies[0], res.stdout)
        self.assertRegex(copies[0], STAMP)

    def test_second_sync_never_overwrites_an_earlier_backup(self):
        self.own_nvim("-- first\n")
        self.assertEqual(self.apps("sync", "nvim", "--yes").returncode, 0)
        first = self.backup_copies(".config/nvim")
        self.own_nvim("-- second\n")
        self.assertEqual(self.apps("sync", "nvim", "--yes").returncode, 0)
        copies = self.backup_copies(".config/nvim")
        self.assertEqual(len(copies), 2)
        contents = []
        for path in copies:
            with open(os.path.join(path, "init.lua"), encoding="utf-8") as fh:
                contents.append(fh.read())
        self.assertEqual(sorted(contents), ["-- first\n", "-- second\n"])
        self.assertEqual(tree(first[0]), {"init.lua": b"-- first\n"})

    def test_backup_folder_name_taken_gets_a_suffix(self):
        self.own_nvim()
        # Occupy every stamp this run could pick, as an earlier backup would.
        os.makedirs(self.backups)
        now = int(time.time())
        stamps = [time.strftime("%Y%m%d-%H%M%S", time.localtime(now + o)) for o in range(-1, 40)]
        for stamp in stamps:
            os.makedirs(os.path.join(self.backups, stamp))
            with open(os.path.join(self.backups, stamp, "keep"), "w", encoding="utf-8") as fh:
                fh.write("earlier backup")
        res = self.apps("sync", "nvim", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        for stamp in stamps:
            with open(os.path.join(self.backups, stamp, "keep"), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "earlier backup")
            self.assertEqual(os.listdir(os.path.join(self.backups, stamp)), ["keep"])
        copies = self.backup_copies(".config/nvim")
        self.assertEqual(len(copies), 1)
        self.assertRegex(copies[0], r"backups/\d{8}-\d{6}-\d+/\.config/nvim$")

    def test_without_confirmation_nothing_is_replaced(self):
        self.own_nvim()
        before = tree(self.nvim)
        res = self.apps("sync", "nvim")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--yes", res.stderr)
        self.assertEqual(tree(self.nvim), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_already_matching_config_is_left_alone(self):
        shutil.copytree(NVIM_SRC, self.nvim)
        res = self.apps("sync", "nvim", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("already matches", res.stdout)
        self.assertFalse(os.path.exists(self.backups))

    def test_missing_config_is_copied_without_backup(self):
        res = self.apps("sync", "nvim", "--dry-run")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("nothing to back up", res.stdout)
        self.assertFalse(os.path.exists(self.nvim))
        res = self.apps("sync", "nvim")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(tree(self.nvim), tree(NVIM_SRC))
        self.assertFalse(os.path.exists(self.backups))

    def test_btop_config_file_is_backed_up_and_replaced(self):
        os.makedirs(os.path.dirname(self.btop))
        with open(self.btop, "w", encoding="utf-8") as fh:
            fh.write("# my btop\n")
        dry = self.apps("sync", "btop", "--dry-run")
        self.assertIn("would back up " + self.btop, dry.stdout)
        with open(self.btop, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "# my btop\n")
        res = self.apps("sync", "btop", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(BTOP_SRC, "rb") as src, open(self.btop, "rb") as fh:
            self.assertEqual(fh.read(), src.read())
        copies = self.backup_copies(".config/btop/btop.conf")
        self.assertEqual(len(copies), 1)
        with open(copies[0], encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "# my btop\n")
        self.assertIn(copies[0], res.stdout)

    def test_app_without_bundled_config_and_missing_app(self):
        res = self.apps("sync", "steam", "--dry-run")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("no bundled config", res.stderr)
        res = self.apps("sync", "--dry-run")
        self.assertNotEqual(res.returncode, 0)

    def test_help_lists_sync(self):
        res = self.apps("--help")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("demiarch apps sync APP [--dry-run] [--yes]", res.stdout)


def load_gui():
    sys.path.insert(0, HYPR)
    spec = importlib.util.spec_from_file_location("apps_settings", os.path.join(HYPR, "apps-settings.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GtkTests(Base):
    @classmethod
    def setUpClass(cls):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
            cls.gtk_ok = bool(Gtk.init_check()[0])
        except Exception:
            cls.gtk_ok = False

    def setUp(self):
        super().setUp()
        if not self.gtk_ok or not os.environ.get("DISPLAY"):
            self.skipTest("GTK3 or a display is not available")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "DEMIARCH_DESTDIR",
                    "STUB_INSTALLED", "PATH"):
            os.environ[key] = self.env[key]
        if HYPR not in sys.path:
            sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
        dg.init()
        self.Gtk, self.GLib, self.dg = Gtk, GLib, dg
        self.gui = load_gui()
        self.app = self.gui.AppsSettings(dg, Gtk, GLib)
        self.app.win.show_all()

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            self.app.win.destroy()
        super().tearDown()

    def pump(self, until, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            if until():
                return True
            time.sleep(0.05)
        return False

    def status(self):
        return self.app.win.status.get_text()

    def confirm_buttons(self, row):
        cancel, replace = row["confirm_box"].get_children()[1].get_children()
        return cancel, replace

    def test_sync_button_only_on_installed_apps_with_bundled_configs(self):
        rows = self.app.rows
        self.assertIsNotNone(rows["nvim"]["sync"])
        self.assertIsNotNone(rows["btop"]["sync"])
        self.assertEqual(rows["nvim"]["sync"].get_label(), "Sync config")
        for app_id in ("spotify", "steam", "nautilus", "vesktop"):
            self.assertIsNone(rows[app_id]["sync"], app_id)
        # Buttons stay in the header row, and the card still ends with its description.
        children = rows["nvim"]["card"].get_children()
        self.assertTrue(rows["nvim"]["sync"].is_ancestor(children[0]))
        self.assertIsInstance(children[-1], self.Gtk.Label)
        self.assertFalse(rows["nvim"]["confirm_box"].get_visible())

    def test_sync_asks_first_and_cancel_changes_nothing(self):
        self.own_nvim()
        before = tree(self.nvim)
        row = self.app.rows["nvim"]
        row["sync"].clicked()
        self.assertTrue(row["confirm_pending"])
        self.assertTrue(row["confirm_box"].get_visible())
        text = row["confirm_label"].get_text()
        self.assertIn("Would back up " + self.nvim, text)
        self.assertIn("Would replace " + self.nvim, text)
        self.assertEqual(tree(self.nvim), before)
        self.assertFalse(os.path.exists(self.backups))
        cancel, _replace = self.confirm_buttons(row)
        cancel.clicked()
        self.assertFalse(row["confirm_pending"])
        self.assertEqual(tree(self.nvim), before)
        self.assertFalse(os.path.exists(self.backups))
        self.assertIn("cancelled", self.status())
        # Confirming does nothing once the question is gone.
        self.app.on_sync_confirm(None, "nvim")
        self.assertFalse(self.app.busy)
        self.assertEqual(tree(self.nvim), before)

    def test_confirm_backs_up_replaces_and_shows_backup_location(self):
        self.own_nvim()
        before = tree(self.nvim)
        self.app.rows["nvim"]["sync"].clicked()
        _cancel, replace = self.confirm_buttons(self.app.rows["nvim"])
        replace.clicked()
        self.assertTrue(self.pump(lambda: not self.app.busy), "sync did not finish")
        self.assertEqual(tree(self.nvim), tree(NVIM_SRC))
        copies = self.backup_copies(".config/nvim")
        self.assertEqual(len(copies), 1)
        self.assertEqual(tree(copies[0]), before)
        self.assertIn(copies[0], self.status())
        self.assertFalse(self.app.rows["nvim"]["confirm_pending"])

    def test_matching_config_needs_no_confirmation(self):
        shutil.copytree(NVIM_SRC, self.nvim)
        self.app.rows["nvim"]["sync"].clicked()
        self.assertFalse(self.app.rows["nvim"]["confirm_pending"])
        self.assertIn("already matches", self.status())
        self.assertFalse(os.path.exists(self.backups))


if __name__ == "__main__":
    unittest.main(verbosity=2)
