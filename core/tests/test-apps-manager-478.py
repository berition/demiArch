#!/usr/bin/env python3
"""Apps manager inline authentication and install progress (demiArch #478).

Checks that the GTK3 Apps window asks for the sudo password inline inside the app's own
card (no separate authentication window), that the password is masked, cleared, and handed
to sudo only through SUDO_ASKPASS, and that the card shows a progress indicator while a
change runs.

Runs against a temporary DEMIARCH_DESTDIR with stub pacman, sudo and curl, and a temporary
HOME and XDG directories, so nothing touches the host. The GTK checks need a display.

  xvfb-run -a python3 core/tests/test-apps-manager-478.py
"""
import importlib.util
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
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
APPS_PY = os.path.join(HYPR, "apps-settings.py")

PACMAN = r'''#!/usr/bin/env bash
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
    [[ -z ${STUB_INSTALL_SLEEP:-} ]] || sleep "$STUB_INSTALL_SLEEP"
    [[ -z ${STUB_INSTALL_FAIL:-} ]] || exit 1
    for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$STUB_INSTALLED"; done ;;
  -Si) exit 1 ;;
esac
exit 0
'''

CURL = r'''#!/usr/bin/env bash
exit 22
'''

# sudo stub: logs its arguments, and when called as "sudo -A" (the apps re-run as root)
# asks SUDO_ASKPASS like sudo does, retrying up to three times on a wrong password.
# On success it makes the test's local.conf folder writable again, standing in for root.
SUDO = r'''#!/usr/bin/env bash
log=${STUB_LOG:-/dev/null}
printf 'sudo %s\n' "$*" >> "$log"
ask=0
for a in "$@"; do [[ $a == -A ]] && ask=1; done
if [[ ${1:-} == -n && -z ${STUB_SUDO_CACHED:-} ]]; then
  echo "sudo: a password is required" >&2
  exit 1
fi
if (( ask )) && [[ -z ${STUB_SUDO_CACHED:-} && -n ${SUDO_ASKPASS:-} ]]; then
  ok=0
  for try in 1 2 3; do
    if pw=$("$SUDO_ASKPASS" "[sudo] password for tester:"); then
      if [[ $pw == "${STUB_SUDO_PASSWORD:-secret}" ]]; then ok=1; break; fi
      echo "Sorry, try again." >&2
    else
      echo "sudo: no password was provided" >&2
      exit 1
    fi
  done
  (( ok )) || { echo "sudo: 3 incorrect password attempts" >&2; exit 1; }
fi
[[ -z ${STUB_CONF_DIR:-} ]] || chmod u+w "$STUB_CONF_DIR"
while [[ ${1:-} == -* ]]; do shift; done
exec "$@"
'''


def load_gui():
    sys.path.insert(0, HYPR)
    spec = importlib.util.spec_from_file_location("apps_settings_478", APPS_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="apps478-")
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        self.conf_dir = os.path.join(self.root, "etc", "demiarch")
        for d in (self.conf_dir, self.home, self.bin):
            os.makedirs(d, exist_ok=True)
        self.installed = os.path.join(self.tmp, "installed")
        self.log = os.path.join(self.tmp, "stub.log")
        with open(self.installed, "w", encoding="utf-8") as fh:
            fh.write("btop\nneovim\nspotify-launcher\n")
        with open(os.path.join(self.conf_dir, "state.conf"), "w", encoding="utf-8") as fh:
            fh.write('DEMIARCH_PROFILE="floating"\nDEMIARCH_SKIP_APPS="spotify vesktop steam"\n')
        for name, body in (("pacman", PACMAN), ("sudo", SUDO), ("curl", CURL)):
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.saved_env = dict(os.environ)
        os.environ.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "TMPDIR": self.tmp,
            "DEMIARCH_DESTDIR": self.root,
            "STUB_INSTALLED": self.installed,
            "STUB_LOG": self.log,
            "STUB_CONF_DIR": self.conf_dir,
            "STUB_SUDO_PASSWORD": "correct horse",
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
        })
        for key in ("DEMIARCH_SKIP_APPS", "DEMIARCH_LOCAL_CONF", "DEMIARCH_SKIP_PACKAGES",
                    "SUDO_ASKPASS", "STUB_SUDO_CACHED", "STUB_INSTALL_SLEEP",
                    "STUB_INSTALL_FAIL"):
            os.environ.pop(key, None)

    def tearDown(self):
        try:
            os.chmod(self.conf_dir, 0o755)
        except OSError:
            pass
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def need_password(self):
        """Make local.conf unwritable, so a change has to go through sudo."""
        if os.geteuid() == 0:
            self.skipTest("root writes local.conf directly, so sudo is never asked")
        os.chmod(self.conf_dir, 0o555)

    def stub_log(self):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""

    def local_conf(self):
        path = os.path.join(self.conf_dir, "local.conf")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return fh.read()


class IpcTests(Base):
    def test_askpass_helper_answers_over_socket_only(self):
        gui = load_gui()
        seen = []

        def on_request(prompt, respond):
            seen.append(prompt)
            respond(True, "pw with spaces")

        server = gui.AskpassIpcServer(on_request)
        try:
            self.assertEqual(stat.S_IMODE(os.stat(server.tmp_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(server.socket_path).st_mode), 0o600)
            wrapper = gui.create_askpass_wrapper(dict(os.environ), server.socket_path)
            try:
                self.assertEqual(stat.S_IMODE(os.stat(wrapper).st_mode), 0o700)
                with open(wrapper, encoding="utf-8") as fh:
                    body = fh.read()
                self.assertIn("--askpass-ipc", body)
                self.assertNotIn("demiarch-updater", body)
                res = subprocess.run([wrapper, "[sudo] password for tester:"],
                                     capture_output=True, text=True, timeout=20)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stdout, "pw with spaces\n")
                self.assertEqual(seen, ["[sudo] password for tester:"])
                self.assertEqual(os.listdir(server.tmp_dir), ["askpass.sock"])
            finally:
                gui.cleanup_askpass_wrapper(wrapper)
            tmp_dir = server.tmp_dir
        finally:
            server.close()
        self.assertFalse(os.path.exists(tmp_dir))

    def test_askpass_helper_cancel_and_missing_socket(self):
        gui = load_gui()
        server = gui.AskpassIpcServer(lambda prompt, respond: respond(False))
        try:
            env = dict(os.environ, DEMIARCH_APPS_ASKPASS_SOCKET=server.socket_path)
            res = subprocess.run([sys.executable, APPS_PY, "--askpass-ipc", "prompt"],
                                 env=env, capture_output=True, text=True, timeout=20)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
        finally:
            server.close()
        env = dict(os.environ)
        env.pop("DEMIARCH_APPS_ASKPASS_SOCKET", None)
        res = subprocess.run([sys.executable, APPS_PY, "--askpass-ipc"], env=env,
                             capture_output=True, text=True, timeout=20)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(res.stdout, "")

    def test_closing_server_cancels_waiting_request(self):
        gui = load_gui()
        server = gui.AskpassIpcServer(lambda prompt, respond: None)
        env = dict(os.environ, DEMIARCH_APPS_ASKPASS_SOCKET=server.socket_path)
        proc = subprocess.Popen([sys.executable, APPS_PY, "--askpass-ipc", "prompt"], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(0.5)
        server.close()
        out, _ = proc.communicate(timeout=20)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(out, "")


def gtk_available():
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        res = Gtk.init_check()
        return res[0] if isinstance(res, tuple) else bool(res)
    except Exception:
        return False


class GtkTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.gtk_ok = gtk_available()

    def setUp(self):
        super().setUp()
        if not self.gtk_ok or not os.environ.get("DISPLAY"):
            self.skipTest("GTK3 or a display is not available")
        if HYPR not in sys.path:
            sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
        dg.init()
        self.Gtk = Gtk
        self.gui = load_gui()
        self.app = self.gui.AppsSettings(dg, Gtk, GLib)
        self.app.win.show_all()
        self.toplevels_before = set(map(id, Gtk.Window.list_toplevels()))

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            self.app.win.destroy()
        super().tearDown()

    def pump(self, until, timeout=40):
        Gtk = self.Gtk
        end = time.time() + timeout
        while time.time() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if until():
                return True
            time.sleep(0.05)
        return False

    def wait_idle(self):
        self.assertTrue(self.pump(lambda: not self.app.busy), "change did not finish")

    def auth_visible(self, app_id):
        row = self.app.rows.get(app_id)
        return bool(row) and row["auth_box"].get_visible()

    def wait_auth(self, app_id):
        self.assertTrue(self.pump(lambda: self.auth_visible(app_id)),
                        f"inline authentication did not appear in the {app_id} card")

    def new_windows(self):
        return [w for w in self.Gtk.Window.list_toplevels()
                if id(w) not in self.toplevels_before and w.get_visible()]

    def submit(self, app_id, password):
        entry = self.app.rows[app_id]["auth_entry"]
        entry.set_text(password)
        entry.activate()
        self.assertEqual(entry.get_text(), "", "password entry not cleared on submit")

    def buttons(self, widget):
        found = []
        if isinstance(widget, self.Gtk.Button):
            found.append(widget)
        if isinstance(widget, self.Gtk.Container):
            for child in widget.get_children():
                found.extend(self.buttons(child))
        return found

    def test_cards_start_without_progress_or_auth(self):
        for app_id, row in self.app.rows.items():
            self.assertFalse(row["progress_box"].get_visible(), app_id)
            self.assertFalse(row["auth_box"].get_visible(), app_id)
            self.assertFalse(row["auth_entry"].get_visibility(), app_id)
            children = row["card"].get_children()
            # The bottom edge of every card is still its description label.
            self.assertIsInstance(children[-1], self.Gtk.Label)
            self.assertTrue(row["control"].is_ancestor(children[0]))

    def test_inline_auth_install_success(self):
        self.need_password()
        row = self.app.rows["nautilus"]
        row["control"].clicked()
        self.assertTrue(self.app.busy)
        # Progress is shown inside the card while the change runs.
        self.assertTrue(row["progress_box"].get_visible())
        self.assertTrue(row["spinner"].get_property("active"))
        self.assertNotEqual(self.app.pulse_source, 0)
        self.assertFalse(row["control"].get_sensitive())
        self.wait_auth("nautilus")
        row = self.app.rows["nautilus"]
        self.assertTrue(row["auth_entry"].is_ancestor(row["card"]))
        self.assertFalse(row["auth_entry"].get_visibility())
        self.assertTrue(row["progress_box"].get_visible())
        for other, orow in self.app.rows.items():
            if other != "nautilus":
                self.assertFalse(orow["auth_box"].get_visible(), other)
        self.assertEqual(self.new_windows(), [], "a separate authentication window opened")
        # Duplicate clicks while busy are ignored.
        self.app.start_change("unmanage", "btop")
        self.submit("nautilus", "correct horse")
        self.wait_idle()
        self.assertEqual(self.app.rows["nautilus"]["state"], "installed")
        self.assertIn("Files is installed", self.app.win.status.get_text())
        self.assertEqual(self.app.pulse_source, 0)
        for orow in self.app.rows.values():
            self.assertFalse(orow["progress_box"].get_visible())
            self.assertFalse(orow["auth_box"].get_visible())
            self.assertEqual(orow["auth_entry"].get_text(), "")
        self.assertIsNone(self.app.askpass_server)
        log = self.stub_log()
        self.assertIn("sudo -A", log)
        self.assertNotIn("correct horse", log)
        for dirpath, _dirs, files in os.walk(self.tmp):
            for name in files:
                with open(os.path.join(dirpath, name), "rb") as fh:
                    self.assertNotIn(b"correct horse", fh.read(), name)
        self.assertIsNotNone(self.local_conf())
        self.assertEqual(self.app.rows["btop"]["state"], "installed")

    def test_wrong_password_retries_inline_then_succeeds(self):
        self.need_password()
        self.app.rows["btop"]["control"].set_active(False)
        self.wait_auth("btop")
        self.submit("btop", "wrong one")
        self.assertTrue(self.pump(
            lambda: self.auth_visible("btop")
            and "Incorrect password" in self.app.rows["btop"]["auth_error"].get_text()),
            "wrong password did not show an inline error")
        row = self.app.rows["btop"]
        self.assertTrue(row["auth_error"].get_visible())
        self.assertEqual(row["auth_entry"].get_text(), "")
        self.assertNotIn("wrong one", self.app.win.status.get_text())
        self.assertEqual(self.new_windows(), [])
        # Retry with the right password succeeds.
        self.submit("btop", "correct horse")
        self.wait_idle()
        self.assertEqual(self.app.rows["btop"]["state"], "user-managed")
        self.assertIn("user managed", self.app.win.status.get_text())

    def test_cancel_restores_card(self):
        self.need_password()
        self.app.rows["spotify"]["control"].set_active(True)
        self.wait_auth("spotify")
        row = self.app.rows["spotify"]
        row["auth_entry"].set_text("typed but cancelled")
        cancel = [b for b in self.buttons(row["auth_box"]) if b.get_label() == "Cancel"][0]
        cancel.clicked()
        self.assertEqual(row["auth_entry"].get_text(), "")
        self.wait_idle()
        self.assertEqual(self.app.rows["spotify"]["state"], "user-managed")
        self.assertFalse(self.app.rows["spotify"]["control"].get_active())
        self.assertIn("Authentication cancelled", self.app.win.status.get_text())
        self.assertTrue(self.app.rows["spotify"]["control"].get_sensitive())
        self.assertFalse(self.app.rows["spotify"]["auth_box"].get_visible())
        self.assertEqual(self.app.pulse_source, 0)
        self.assertIsNone(self.local_conf())
        # A later change can authenticate again normally, with no stale error.
        os.chmod(self.conf_dir, 0o555)
        self.app.rows["nautilus"]["control"].clicked()
        self.wait_auth("nautilus")
        self.assertEqual(self.app.auth_attempts, 1)
        self.assertFalse(self.app.rows["nautilus"]["auth_error"].get_visible())
        self.submit("nautilus", "correct horse")
        self.wait_idle()
        self.assertEqual(self.app.rows["nautilus"]["state"], "installed")

    def test_inline_auth_cancel_never_runs_sudo(self):
        self.need_password()
        for attempt in range(1, 4):
            self.app.rows["nautilus"]["control"].clicked()
            self.wait_auth("nautilus")
            row = self.app.rows["nautilus"]
            self.submit("nautilus", "")
            self.assertTrue(self.auth_visible("nautilus"))
            cancel = [b for b in self.buttons(row["auth_box"]) if b.get_label() == "Cancel"][0]
            cancel.clicked()
            self.wait_idle()
            self.assertFalse(self.auth_visible("nautilus"))
            self.assertIsNone(self.local_conf())
            calls = [l for l in self.stub_log().splitlines() if l.startswith("sudo ")]
            # Only the initial non-interactive check; no authentication attempt reaches sudo.
            self.assertEqual(len(calls), attempt, calls)
            self.assertTrue(all(c.startswith("sudo -n ") for c in calls), calls)

    def test_cached_sudo_asks_nothing_and_shows_progress(self):
        self.need_password()
        os.environ["STUB_SUDO_CACHED"] = "1"
        os.environ["STUB_INSTALL_SLEEP"] = "2"
        row = self.app.rows["nautilus"]
        row["control"].clicked()
        self.assertTrue(self.pump(lambda: "pacman -S" in self.stub_log(), timeout=20))
        row = self.app.rows["nautilus"]
        self.assertTrue(self.app.busy)
        self.assertTrue(row["progress_box"].get_visible())
        self.assertIn("Installing Files", row["progress_label"].get_text())
        self.assertFalse(row["auth_box"].get_visible())
        self.assertFalse(row["control"].get_sensitive())
        # The bar keeps pulsing while the install runs (GTK does not expose the pulse
        # position through get_fraction, so count the pulse callbacks).
        before = self.app.pulse_count
        self.assertTrue(self.pump(lambda: self.app.pulse_count >= before + 2, timeout=3))
        self.wait_idle()
        self.assertEqual(self.app.rows["nautilus"]["state"], "installed")
        self.assertFalse(self.app.rows["nautilus"]["progress_box"].get_visible())
        self.assertEqual(self.app.pulse_source, 0)

    def test_failed_install_stops_progress_and_reports(self):
        os.environ["STUB_INSTALL_FAIL"] = "1"
        self.app.rows["nautilus"]["control"].clicked()
        self.assertTrue(self.app.rows["nautilus"]["progress_box"].get_visible())
        self.wait_idle()
        self.assertEqual(self.app.rows["nautilus"]["state"], "not-installed")
        self.assertIn("Could not install Files", self.app.win.status.get_text())
        self.assertFalse(self.app.rows["nautilus"]["progress_box"].get_visible())
        self.assertEqual(self.app.pulse_source, 0)
        self.assertTrue(self.app.rows["nautilus"]["control"].get_sensitive())

    def test_destroy_while_waiting_for_password_cleans_up(self):
        self.need_password()
        self.app.rows["nautilus"]["control"].clicked()
        self.wait_auth("nautilus")
        server_dir = self.app.askpass_server.tmp_dir
        wrapper = self.app.askpass_wrapper
        proc = self.app.proc
        self.app.rows["nautilus"]["auth_entry"].set_text("left behind")
        self.app.win.destroy()
        self.assertTrue(self.app.closed)
        self.assertEqual(self.app.pulse_source, 0)
        self.assertEqual(self.app.rows["nautilus"]["auth_entry"].get_text(), "")
        self.assertFalse(os.path.exists(server_dir))
        self.assertFalse(os.path.exists(wrapper))
        self.assertTrue(self.pump(lambda: proc is None or proc.poll() is not None, timeout=20),
                        "the change kept running after the window was destroyed")
        self.app = None


if __name__ == "__main__":
    unittest.main(verbosity=2)
