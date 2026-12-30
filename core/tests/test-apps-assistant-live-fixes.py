#!/usr/bin/env python3
"""Apps window fixes for the local assistant and Sync config confirmation."""
import importlib.util
import os
import shutil
import sys
import tempfile
import time
import unittest

if (not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
        and shutil.which("xvfb-run") and not os.environ.get("DEMIARCH_TEST_APPS_ASSISTANT_XVFB")):
    os.environ["DEMIARCH_TEST_APPS_ASSISTANT_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
APPS_PY = os.path.join(HYPR, "apps-settings.py")

SUDO = """#!/usr/bin/env bash
log=${STUB_LOG:-/dev/null}
printf 'sudo %s\\n' "$*" >> "$log"
ask=0
for a in "$@"; do [[ $a == -A ]] && ask=1; done
if (( ask )) && [[ -n ${SUDO_ASKPASS:-} ]]; then
  if pw=$("$SUDO_ASKPASS" "[sudo] password for tester:"); then
    [[ $pw == "${STUB_SUDO_PASSWORD:-secret}" ]] || exit 1
  else
    exit 1
  fi
fi
[[ -z ${STUB_CONF_DIR:-} ]] || chmod u+w "$STUB_CONF_DIR"
while [[ ${1:-} == -* ]]; do shift; done
exec "$@"
"""

PACMAN = """#!/usr/bin/env bash
exit 0
"""


def load_gui():
    sys.path.insert(0, HYPR)
    spec = importlib.util.spec_from_file_location("apps_settings_live", APPS_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AssistantWindowTests(unittest.TestCase):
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
        if not self.gtk_ok or not os.environ.get("DISPLAY"):
            self.skipTest("GTK3 or a display is not available")
        self.tmp = tempfile.mkdtemp(prefix="apps-assistant-live-")
        self.home = os.path.join(self.tmp, "home")
        self.root = os.path.join(self.tmp, "root")
        self.bin = os.path.join(self.tmp, "bin")
        self.conf = os.path.join(self.root, "etc", "demiarch")
        for path in (self.home, self.conf, self.bin, os.path.join(self.root, "var", "lib", "demiarch")):
            os.makedirs(path, exist_ok=True)
        for name, body in (("sudo", SUDO), ("pacman", PACMAN)):
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.log = os.path.join(self.tmp, "stub.log")
        self.saved = dict(os.environ)
        os.environ.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_RUNTIME_DIR": os.path.join(self.tmp, "runtime"),
            "TMPDIR": self.tmp,
            "DEMIARCH_DESTDIR": self.root,
            "DEMIARCH_COMMAND": os.path.join(CORE, "bin", "demiarch"),
            "STUB_LOG": self.log,
            "STUB_CONF_DIR": self.conf,
            "STUB_SUDO_PASSWORD": "secret",
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
        })
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
        if os.geteuid() != 0:
            os.chmod(self.conf, 0o555)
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
        try:
            os.chmod(self.conf, 0o755)
        except OSError:
            pass
        os.environ.clear()
        os.environ.update(self.saved)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pump(self, until, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            if until():
                return True
            time.sleep(0.05)
        return False

    def walk(self, widget):
        yield widget
        if isinstance(widget, self.Gtk.Container):
            for child in widget.get_children():
                yield from self.walk(child)

    def test_uninstall_confirm_appears_and_models_stay_unticked(self):
        buttons = [b for b in self.walk(self.app.list_box)
                   if isinstance(b, self.Gtk.Button) and b.get_label() == "Uninstall"]
        self.assertGreaterEqual(len(buttons), 2)
        self.assertFalse(self.app.assistant_confirm.get_visible())
        buttons[0].clicked()
        self.assertTrue(self.app.assistant_confirm.get_visible())
        self.assertFalse(self.app.assistant_models.get_active())
        self.assertFalse(os.path.exists(self.log))
        self.assertFalse(self.app.busy)

    def test_assistant_switch_asks_for_the_password_inline(self):
        if os.geteuid() == 0:
            self.skipTest("root writes local.conf directly")
        switches = [w for w in self.walk(self.app.list_box) if isinstance(w, self.Gtk.Switch)]
        switch = switches[-1]
        switch.set_active(True)
        self.assertTrue(self.pump(lambda: self.app.assistant_auth["auth_box"].get_visible()),
                        "assistant password prompt did not appear")
        with open(self.log, encoding="utf-8") as fh:
            logged = fh.read()
        self.assertIn("sudo -A", logged)
        entry = self.app.assistant_auth["auth_entry"]
        entry.set_text("secret")
        entry.activate()
        self.assertTrue(self.pump(lambda: not self.app.busy), "assistant change did not finish")

    def test_sync_confirmation_scrolls_into_view(self):
        source = open(APPS_PY, encoding="utf-8").read()
        self.assertIn('self.scroll_widget_into_view(row["confirm_box"])', source)
        row = self.app.rows.get("nvim")
        if row is None:
            self.skipTest("Neovim row is not shown")
        row["confirm_box"].set_no_show_all(False)
        row["confirm_box"].show_all()
        self.app.scroll_widget_into_view(row["confirm_box"])
        self.pump(lambda: True, timeout=0.2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
