#!/usr/bin/env python3
"""Apps manager (demiArch #407): "demiarch apps" and the GTK3 Apps window in the dA Settings Hub.

Runs against a temporary DEMIARCH_DESTDIR with stub pacman, sudo and module commands, and a
temporary HOME, so nothing touches the host. The GTK checks need a display (xvfb-run -a).

  xvfb-run -a python3 core/tests/test-apps-manager-407.py
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
DEMIARCH = os.path.join(CORE, "bin", "demiarch")
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")

PACMAN = r'''#!/usr/bin/env bash
# Stub pacman: installed packages are listed in $STUB_INSTALLED; -S installs into it.
log=${STUB_LOG:-/dev/null}
printf 'pacman %s\n' "$*" >> "$log"
installed() { grep -qx -- "$1" "$STUB_INSTALLED" 2>/dev/null; }
case ${1:-} in
  -Qqo) exit 1 ;;
  -Q)
    shift; [[ ${1:-} == -- ]] && shift
    for p in "$@"; do installed "$p" && echo "$p 1.0-1" || exit 1; done ;;
  -T)
    shift
    for p in "$@"; do installed "$p" || echo "$p"; done ;;
  -S*)
    [[ -z ${STUB_INSTALL_FAIL:-} ]] || exit 1
    for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$STUB_INSTALLED"; done ;;
  -Si) exit 1 ;;
esac
exit 0
'''

CURL = r'''#!/usr/bin/env bash
# Stub curl: records the URL and fails, so a pinned download never leaves the machine.
url=
for a in "$@"; do [[ $a == http* ]] && url=$a; done
printf 'curl %s\n' "$url" >> "${STUB_LOG:-/dev/null}"
exit 22
'''

SUDO = r'''#!/usr/bin/env bash
printf 'sudo %s\n' "$*" >> "${STUB_LOG:-/dev/null}"
[[ -z ${STUB_SUDO_FAIL:-} ]] || { echo "sudo: a password is required" >&2; exit 1; }
while [[ ${1:-} == -* ]]; do shift; done
exec "$@"
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="apps407-")
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        for d in (os.path.join(self.root, "etc", "demiarch"), self.home, self.bin):
            os.makedirs(d, exist_ok=True)
        self.installed = os.path.join(self.tmp, "installed")
        self.log = os.path.join(self.tmp, "stub.log")
        with open(self.installed, "w", encoding="utf-8") as fh:
            fh.write("btop\nneovim\nspotify-launcher\n")
        with open(os.path.join(self.root, "etc", "demiarch", "state.conf"), "w", encoding="utf-8") as fh:
            fh.write('DEMIARCH_PROFILE="floating"\nDEMIARCH_SKIP_APPS="spotify vesktop steam"\n')
        for name, body in (("pacman", PACMAN), ("sudo", SUDO), ("curl", CURL)):
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.env = dict(os.environ)
        self.env.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "DEMIARCH_DESTDIR": self.root,
            "STUB_INSTALLED": self.installed,
            "STUB_LOG": self.log,
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
        })
        self.env.pop("DEMIARCH_SKIP_APPS", None)
        self.env.pop("DEMIARCH_LOCAL_CONF", None)
        self.env.pop("DEMIARCH_SKIP_PACKAGES", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def apps(self, *args, **extra):
        env = dict(self.env)
        env.update(extra)
        return subprocess.run([DEMIARCH, "apps", *args], env=env, capture_output=True,
                              text=True, timeout=80, stdin=subprocess.DEVNULL)

    def status(self):
        res = self.apps("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def states(self):
        return {a["id"]: a["state"] for a in self.status()["apps"]}

    def local_conf(self):
        path = os.path.join(self.root, "etc", "demiarch", "local.conf")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def set_local(self, text):
        with open(os.path.join(self.root, "etc", "demiarch", "local.conf"), "w", encoding="utf-8") as fh:
            fh.write(text)


class CliTests(Base):
    def test_status_states_from_state_conf(self):
        data = self.status()
        self.assertEqual([a["id"] for a in data["apps"]],
                         ["brave-origin", "grok-bot", "nautilus", "btop", "nvim", "spotify",
                          "vesktop", "steam"])
        st = {a["id"]: a["state"] for a in data["apps"]}
        self.assertEqual(st["btop"], "installed")
        self.assertEqual(st["spotify"], "user-managed")
        self.assertEqual(st["steam"], "not-installed")
        self.assertEqual(st["nautilus"], "not-installed")
        self.assertEqual(data["managed_from"], "state.conf")
        labels = {a["id"]: a["state_label"] for a in data["apps"]}
        self.assertEqual(labels["spotify"], "User managed")
        text = self.apps("status").stdout
        self.assertIn("User managed", text)
        self.assertIn("Not managed by demiArch: spotify vesktop steam", text)
        self.assertEqual(self.apps().stdout, text)

    def test_local_conf_overrides_state_conf(self):
        self.set_local('LIB32_DRIVERS=no\nSKIP_APPS="btop"\n')
        data = self.status()
        st = {a["id"]: a["state"] for a in data["apps"]}
        self.assertEqual(st["btop"], "user-managed")
        self.assertEqual(st["spotify"], "installed")
        self.assertEqual(data["managed_from"], "local.conf")
        self.set_local('SKIP_APPS=""\n')
        self.assertEqual(self.status()["unmanaged"], "")

    def test_unmanage_and_manage(self):
        res = self.apps("unmanage", "btop")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["btop"], "user-managed")
        conf = self.local_conf()
        self.assertIn('SKIP_APPS="btop spotify vesktop steam"', conf)
        with open(self.installed, encoding="utf-8") as fh:
            self.assertIn("btop", fh.read().split())
        self.assertIn("unmanage btop", self.apps("last").stdout)
        # Other lines in local.conf are kept.
        self.set_local("LIB32_DRIVERS=no\n" + conf)
        res = self.apps("manage", "btop")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["btop"], "installed")
        conf = self.local_conf()
        self.assertIn("LIB32_DRIVERS=no", conf)
        self.assertIn('SKIP_APPS="spotify vesktop steam"', conf)
        self.assertEqual(conf.count("SKIP_APPS="), 1)
        self.assertEqual(json.loads(self.apps("last", "--json").stdout)["last"].split(" ", 1)[1],
                         "manage btop: managed by demiArch")

    def test_manage_takes_over_user_installed_app(self):
        res = self.apps("manage", "spotify")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["spotify"], "installed")

    def stub_log(self):
        if not os.path.exists(self.log):
            return ""
        with open(self.log, encoding="utf-8") as fh:
            return fh.read()

    def test_manage_installs_missing_pinned_theming(self):
        # Turning on demiArch management for a Spotify or Steam installed by hand must still
        # install the pinned theming (Spicetify, Millennium, Material-Theme) when it is missing.
        # DEMIARCH_SKIP_PACKAGES would make apps_install_pinned return before downloading.
        spice = os.path.join(self.root, "usr", "local", "lib", "demiarch-spicetify")
        self.assertFalse(os.path.exists(os.path.join(spice, ".demiarch-version")))
        res = self.apps("manage", "spotify")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["spotify"], "installed")
        log = self.stub_log()
        self.assertIn("spicetify/cli/releases/download/", log)
        self.assertIn("could not download Spicetify", res.stdout + res.stderr)

        with open(self.installed, "a", encoding="utf-8") as fh:
            fh.write("steam\n")
        self.assertEqual(self.states()["steam"], "user-managed")
        open(self.log, "w", encoding="utf-8").close()
        res = self.apps("manage", "steam")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["steam"], "installed")
        log = self.stub_log()
        self.assertIn("Millennium/releases/download/", log)
        self.assertIn("Material-Theme/tar.gz/", log)

        # A dry run plans the same pinned install and still changes nothing.
        self.set_local('SKIP_APPS="spotify steam"\n')
        open(self.log, "w", encoding="utf-8").close()
        res = self.apps("manage", "spotify", "--dry-run")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("would install Spicetify", res.stdout)
        self.assertNotIn("curl ", self.stub_log())
        self.assertEqual(self.states()["spotify"], "user-managed")

    def test_install(self):
        res = self.apps("install", "nautilus")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(self.states()["nautilus"], "installed")
        with open(self.installed, encoding="utf-8") as fh:
            self.assertIn("nautilus", fh.read().split())
        # nautilus was not skipped, so the unmanaged list stays as it was.
        self.assertIn('SKIP_APPS="spotify vesktop steam"', self.local_conf())
        self.assertIn("install nautilus", self.apps("last").stdout)

    def test_install_failure_keeps_management(self):
        res = self.apps("install", "nautilus", STUB_INSTALL_FAIL="1")
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.states()["nautilus"], "not-installed")
        self.assertIsNone(self.local_conf())
        self.assertIn("install nautilus failed", self.apps("last").stdout)

    def test_dry_run_changes_nothing(self):
        for args in (["install", "nautilus", "--dry-run"], ["--dry-run", "unmanage", "btop"],
                     ["manage", "spotify", "--dry-run"]):
            res = self.apps(*args)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("would", res.stdout)
        self.assertIsNone(self.local_conf())
        self.assertEqual(self.apps("last").stdout.strip(), "none")
        st = self.states()
        self.assertEqual(st["nautilus"], "not-installed")
        self.assertEqual(st["btop"], "installed")
        with open(self.log, encoding="utf-8") as fh:
            self.assertNotIn("sudo", fh.read())

    def test_bad_input_and_noop(self):
        self.assertNotEqual(self.apps("install", "emacs").returncode, 0)
        self.assertNotEqual(self.apps("unmanage").returncode, 0)
        self.assertNotEqual(self.apps("frobnicate").returncode, 0)
        self.assertNotEqual(self.apps("manage", "steam").returncode, 0)
        self.assertNotEqual(self.apps("unmanage", "steam").returncode, 0)
        res = self.apps("unmanage", "spotify")
        self.assertEqual(res.returncode, 0)
        self.assertIn("already user managed", res.stdout)
        self.assertIsNone(self.local_conf())
        res = self.apps("install", "btop")
        self.assertIn("already installed", res.stdout)

    def test_sudo_cancelled(self):
        if os.geteuid() == 0:
            conf_dir = os.path.join(self.root, "etc", "demiarch")
            os.chmod(conf_dir, 0o555)
            try:
                res = self.apps("unmanage", "btop", STUB_SUDO_FAIL="1")
            finally:
                os.chmod(conf_dir, 0o755)
            # Root writes directly, so sudo is never asked.
            self.assertEqual(res.returncode, 0, res.stderr)
            return
        conf_dir = os.path.join(self.root, "etc", "demiarch")
        os.chmod(conf_dir, 0o555)
        try:
            res = self.apps("unmanage", "btop", STUB_SUDO_FAIL="1")
        finally:
            os.chmod(conf_dir, 0o755)
        self.assertNotEqual(res.returncode, 0)
        self.assertIsNone(self.local_conf())

    def test_help(self):
        res = self.apps("--help")
        self.assertEqual(res.returncode, 0)
        for word in ("status [--json]", "--dry-run", "last [--json]", "unmanage"):
            self.assertIn(word, res.stdout)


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
            Gtk.init_check()
            cls.gtk_ok = Gtk.init_check()[0] if isinstance(Gtk.init_check(), tuple) else True
        except Exception:
            cls.gtk_ok = False

    def setUp(self):
        super().setUp()
        if not self.gtk_ok or not os.environ.get("DISPLAY"):
            self.skipTest("GTK3 or a display is not available")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "DEMIARCH_DESTDIR",
                    "STUB_INSTALLED", "STUB_LOG", "PATH"):
            os.environ[key] = self.env[key]
        os.environ.pop("DEMIARCH_SKIP_APPS", None)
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
            while Gtk_events_pending(self.Gtk):
                self.Gtk.main_iteration_do(False)
            if until():
                return True
            time.sleep(0.05)
        return False

    def wait_idle(self):
        self.assertTrue(self.pump(lambda: not self.app.busy), "change did not finish")

    def test_window_lists_apps_with_states(self):
        self.assertIsInstance(self.app.win, self.dg.SettingsWindow)
        self.assertEqual(len(self.app.rows), 8)
        self.assertEqual(self.app.rows["btop"]["state"], "installed")
        self.assertEqual(self.app.rows["spotify"]["state"], "user-managed")
        self.assertEqual(self.app.rows["nautilus"]["state"], "not-installed")
        self.assertIsInstance(self.app.rows["nautilus"]["control"], self.Gtk.Button)
        self.assertEqual(self.app.rows["nautilus"]["control"].get_label(), "Install")
        self.assertIsInstance(self.app.rows["btop"]["control"], self.Gtk.Switch)
        self.assertTrue(self.app.rows["btop"]["control"].get_active())
        self.assertFalse(self.app.rows["spotify"]["control"].get_active())
        self.assertEqual(self.app.rows["spotify"]["badge"].get_text(), "User managed")
        # Controls sit in the header row, not at the bottom edge of a card.
        for row in self.app.rows.values():
            children = row["card"].get_children()
            self.assertIsInstance(children[-1], self.Gtk.Label)
            self.assertTrue(row["control"].is_ancestor(children[0]))

    def test_toggle_releases_and_takes_over(self):
        self.app.rows["btop"]["control"].set_active(False)
        self.assertTrue(self.app.busy)
        self.assertFalse(self.app.rows["nvim"]["control"].get_sensitive())
        self.wait_idle()
        self.assertEqual(self.app.rows["btop"]["state"], "user-managed")
        self.assertIn("user managed", self.app.win.status.get_text())
        self.assertTrue(self.app.rows["nvim"]["control"].get_sensitive())
        self.app.rows["btop"]["control"].set_active(True)
        self.wait_idle()
        self.assertEqual(self.app.rows["btop"]["state"], "installed")
        self.assertIn("managed by demiArch", self.app.win.status.get_text())

    def test_install_button(self):
        self.app.rows["nautilus"]["control"].clicked()
        self.wait_idle()
        self.assertEqual(self.app.rows["nautilus"]["state"], "installed")
        self.assertIn("Files is installed and managed by demiArch", self.app.win.status.get_text())

    def test_error_recovery(self):
        os.environ["STUB_INSTALL_FAIL"] = "1"
        try:
            self.app.rows["nautilus"]["control"].clicked()
            self.wait_idle()
        finally:
            os.environ.pop("STUB_INSTALL_FAIL", None)
        self.assertEqual(self.app.rows["nautilus"]["state"], "not-installed")
        self.assertIn("Could not install Files", self.app.win.status.get_text())
        self.assertTrue(self.app.rows["nautilus"]["control"].get_sensitive())
        self.assertTrue(self.app.rows["nautilus"]["control"].get_style_context() is not None)

    def test_concurrent_changes_ignored(self):
        self.app.rows["nautilus"]["control"].clicked()
        self.app.start_change("unmanage", "btop")
        self.wait_idle()
        self.assertEqual(self.states()["btop"], "installed")

    def test_hub_registration(self):
        entry = os.path.join(CORE, "desktops", "shared", "settings-apps", "demiarch-apps.desktop")
        with open(entry, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("X-demiArch-Action=apps.sh", text)
        self.assertIn("settings.sh launch apps", text)
        res = subprocess.run(["bash", os.path.join(HYPR, "settings.sh"), "list"], env=self.env,
                             capture_output=True, text=True, timeout=30)
        self.assertIn("apps\tApps\t", res.stdout)
        for mode in ("floating", "tiling"):
            with open(os.path.join(CORE, "desktops", mode, "profile.conf"), encoding="utf-8") as fh:
                profile = fh.read()
            self.assertIn("shared/hypr/apps-settings.py:hypr/apps-settings.py", profile)
            self.assertIn("shared/hypr/apps.sh:hypr/apps.sh", profile)
        dump = subprocess.run([sys.executable, os.path.join(HYPR, "apps-settings.py"), "--dump"],
                              env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(len(json.loads(dump.stdout)["apps"]), 8)


def Gtk_events_pending(Gtk):
    return Gtk.events_pending()


if __name__ == "__main__":
    unittest.main(verbosity=2)
