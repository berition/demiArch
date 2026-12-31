#!/usr/bin/env python3
"""Login Screen pending changes, Apply and Discard (#749), standalone and in Settings.

Uses a temporary config and a stub sudo:
  xvfb-run -a python3 core/tests/test-ly-apply-749.py
"""
import importlib.util
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load("ly_base_749", os.path.join(HERE, "test-ly-settings-140.py"))

SUDO = r'''#!PYTHON
import json, os, sys, subprocess, time

log = os.environ["STUB_LOG"]
record = {"args": sys.argv[1:]}
secret = "test-password-749"
record["env_leak"] = any(secret in v for v in os.environ.values())
with open(log, "a") as fh:
    fh.write(json.dumps(record) + "\n")

args = list(sys.argv[1:])
while args and args[0].startswith("-"):
    args.pop(0)

for attempt in range(3):
    ask = subprocess.run([os.environ["SUDO_ASKPASS"], "Password:"],
                         capture_output=True, text=True)
    if ask.returncode != 0:
        print("sudo: no password was provided", file=sys.stderr)
        sys.exit(1)
    if ask.stdout.rstrip("\n") == secret:
        break
    if os.environ.get("STUB_ONE_TRY"):
        print("sudo: 1 incorrect password attempt", file=sys.stderr)
        sys.exit(1)
    print("Sorry, try again.", file=sys.stderr)
else:
    print("sudo: 3 incorrect password attempts", file=sys.stderr)
    sys.exit(1)

gate = os.path.join(os.environ["STUB_TMP"], "gate")
if os.environ.get("STUB_WAIT"):
    deadline = time.time() + 15
    while not os.path.exists(gate) and time.time() < deadline:
        time.sleep(0.02)

if os.environ.get("STUB_FAIL"):
    print("ly-settings: could not write the login screen config", file=sys.stderr)
    sys.exit(1)

directory = os.path.dirname(os.environ["LY_CONFIG"])
os.chmod(directory, 0o755)
os.chmod(os.environ["LY_CONFIG"], 0o644)
os.execv(args[0], args)
'''


class FlowBase(base.Base):
    embedded = False

    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        dg.init()
        cls.dg, cls.Gtk, cls.Gdk, cls.GLib = dg, Gtk, Gdk, GLib

    def setUp(self):
        super().setUp()
        if os.geteuid() == 0:
            super().tearDown()
            self.skipTest("root writes the config directly")
        self.saved_env = dict(os.environ)
        for k in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "LY_CONFIG"):
            os.environ[k] = self.env[k]
        self.log = os.path.join(self.tmp, "sudo.log")
        os.environ.update({
            "PATH": os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"],
            "STUB_LOG": self.log,
            "STUB_TMP": self.tmp,
        })
        for k in ("STUB_WAIT", "STUB_FAIL", "STUB_ONE_TRY"):
            os.environ.pop(k, None)
        sudo = os.path.join(self.tmp, "bin", "sudo")
        with open(sudo, "w") as fh:
            fh.write(SUDO.replace("#!PYTHON", "#!" + sys.executable))
        os.chmod(sudo, 0o755)
        pkexec = os.path.join(self.tmp, "bin", "pkexec")
        with open(pkexec, "w") as fh:
            fh.write("#!/bin/sh\necho pkexec >> \"$STUB_LOG\"\nexit 1\n")
        os.chmod(pkexec, 0o755)

        self.original = base.read(self.config)
        os.chmod(self.config, 0o444)
        self.mod = load("ly_settings_749", os.path.join(HYPR, "ly-settings.py"))
        self.shell = None
        if self.embedded:
            name = "settings_window_749"
            previous = sys.modules.get(name)
            settings = load(name, os.path.join(HYPR, "settings-window.py"))
            sys.modules[name] = settings

            def restore():
                if previous is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = previous
            self.addCleanup(restore)
            self.shell = settings.SettingsShell(self.dg, self.Gtk, self.GLib, start_page="login")
            self.app = self.shell.pages["login"][1]
            self.top = self.shell.win
        else:
            self.app = self.mod.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, self.config)
            self.top = self.app.win
        self.top.show_all()
        self.pump()

    def tearDown(self):
        with open(os.path.join(self.tmp, "gate"), "w"):
            pass
        self.app.on_destroy()
        self.top.destroy()
        self.pump()
        os.environ.clear()
        os.environ.update(self.saved_env)
        super().tearDown()

    def pump(self, seconds=0.15):
        end = time.time() + seconds
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def wait_for(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.04)
            if cond():
                return True
        return False

    def calls(self):
        if not os.path.exists(self.log):
            return []
        return [json.loads(line) for line in base.read(self.log).splitlines()]

    def status(self):
        return self.app.apply_status.get_text()

    def submit(self, password="test-password-749"):
        self.app.auth_entry.set_text(password)
        self.app.auth_confirm.clicked()

    def preview(self):
        if self.app.preview is not None:
            return self.app.preview._settings
        return self.app.preview_settings()

    def assert_unchanged(self):
        self.assertEqual(base.read(self.config), self.original)
        self.assertFalse(os.path.exists(self.config + ".demiarch-overrides"))

    def test_edits_stay_pending_until_apply(self):
        a = self.app
        a.preset_buttons["purple-gradient"].clicked()
        a.switches["hide_key_hints"].set_active(True)
        a.colors["border_fg"][0].set_text("#ff0000")
        a.clock.set_text("%H:%M")
        a.frame_delay.set_value(80)
        self.pump()
        self.assertTrue(a.model.dirty)
        self.assertTrue(a.apply_button.get_visible())
        self.assertTrue(a.apply_button.get_sensitive())
        self.assertTrue(a.discard_button.get_visible())
        self.assertEqual(self.preview()["animation"], "colormix")
        self.assertEqual(self.preview()["hide_key_hints"], "true")
        self.assertEqual(self.preview()["border_fg"], "0x00ff0000")
        self.assert_unchanged()
        self.assertEqual(self.calls(), [])

        a.apply_button.clicked()
        self.pump()
        self.assertEqual(a.flow, "password")
        self.assertFalse(a.apply_button.get_visible())
        self.assertTrue(a.auth.get_visible())
        self.assertIs(a.auth.get_parent(), a.apply_button.get_parent())
        self.assert_unchanged()
        self.assertEqual(self.calls(), [])

        a.on_auth_cancel()
        self.assertTrue(a.model.dirty)
        self.assertEqual(self.calls(), [])
        # Prepare a saved custom value, as an earlier session would have saved it.
        os.chmod(self.config, 0o644)
        self.mod.save(self.config, {"numlock": "false"})
        os.chmod(self.config, 0o444)
        saved_config = base.read(self.config)
        a.on_reset()
        self.pump()
        self.assertEqual(self.preview()["animation"], "none")
        self.assertTrue(a.model.resetting)
        self.assertEqual(base.read(self.config), saved_config)
        self.assertEqual(self.calls(), [])

        a.apply_button.clicked()
        self.submit()
        self.assertTrue(self.wait_for(lambda: a.flow == "applied"), self.status())
        self.assertEqual(len(self.calls()), 1)

    def test_shared_rows_reset_to_shipped_defaults_until_apply(self):
        a = self.app
        a.on_reset()
        self.pump()
        self.assertEqual(set(a.setting_rows), set(self.mod.KEYS))
        for key, row in a.setting_rows.items():
            self.assertIsInstance(row.reset_slot, self.dg.ResetSlot, key)
            self.assertIsInstance(row.modified_indicator, self.dg.ModifiedIndicator, key)
            self.assertIsInstance(row.modified_indicator.get_parent(), self.dg.SettingsCard, key)
            self.assertFalse(row.modified_indicator.get_visible(), key)
            self.assertFalse(row.reset_button.get_visible(), key)

        defaults = self.mod.load_defaults()
        numeric = "animation_frame_delay"
        a.model.set(numeric, "0" + defaults[numeric])
        a.sync_actions()
        self.assertFalse(a.setting_rows[numeric].modified_indicator.get_visible())

        a.switches["numlock"].set_active(defaults["numlock"] != "true")
        a.frame_delay.set_value(int(defaults[numeric]) + 1)
        a.colors["fg"][0].set_text("invalid")
        self.pump()
        for key in ("numlock", numeric, "fg"):
            row = a.setting_rows[key]
            self.assertTrue(row.modified_indicator.get_visible(), key)
            self.assertTrue(row.reset_button.get_visible(), key)
            row.reset_button.clicked()
            self.pump()
            self.assertTrue(self.mod.same_value(key, a.model.pending[key], defaults[key]), key)
            self.assertFalse(row.modified_indicator.get_visible(), key)
            self.assertFalse(row.reset_button.get_visible(), key)
        self.assertFalse(a.model.invalid)
        self.assert_unchanged()
        self.assertEqual(self.calls(), [])

    def test_discard_restores_saved_state_and_preview(self):
        a = self.app
        saved = dict(a.model.saved)
        a.preset_buttons["colormix"].clicked()
        a.switches["hide_borders"].set_active(True)
        a.colors["fg"][0].set_text("not-a-color")
        self.pump()
        self.assertTrue(a.model.invalid)
        self.assertFalse(a.apply_button.get_sensitive())
        self.assertTrue(a.discard_button.get_visible())
        a.discard_button.clicked()
        self.pump()
        self.assertFalse(a.model.dirty)
        self.assertEqual(a.model.pending, saved)
        self.assertFalse(a.discard_button.get_visible())
        self.assertFalse(a.apply_button.get_sensitive())
        self.assertEqual(a.colors["fg"][0].get_text(), saved["fg"])
        self.assertFalse(a.switches["hide_borders"].get_active())
        for key in saved:
            self.assertEqual(self.preview()[key], saved[key], key)
        self.assert_unchanged()
        self.assertEqual(self.calls(), [])

    def test_wrong_password_failure_and_success(self):
        a = self.app
        a.switches["hide_borders"].set_active(True)
        a.apply_button.clicked()

        os.environ["STUB_WAIT"] = "1"
        self.submit("wrong")
        self.assertEqual(a.flow, "applying")
        self.assertTrue(self.wait_for(lambda: a.flow == "wrong_password"), self.status())
        self.assertIn("Wrong password", self.status())
        self.assertTrue(a.auth.get_visible())
        self.assertEqual(a.auth_entry.get_text(), "")
        self.assertTrue(a.model.dirty)
        self.assert_unchanged()

        # Discard stops the waiting authentication and restores the saved state.
        a.discard_button.clicked()
        self.assertTrue(self.wait_for(lambda: not a.model.dirty and not a.busy), self.status())
        self.assertFalse(a.switches["hide_borders"].get_active())
        self.assertIsNone(a.askpass_server)

        a.switches["hide_borders"].set_active(True)
        a.apply_button.clicked()
        os.environ.pop("STUB_WAIT")
        os.environ["STUB_FAIL"] = "1"
        self.submit()
        self.assertTrue(self.wait_for(lambda: a.flow == "failed"), self.status())
        self.assertEqual(self.status(), "Failed: could not write the login screen config")
        self.assertTrue(a.apply_button.get_visible())
        self.assertTrue(a.discard_button.get_visible())
        self.assertTrue(a.model.dirty)
        self.assert_unchanged()

        os.environ.pop("STUB_FAIL")
        os.environ["STUB_WAIT"] = "1"
        a.apply_button.clicked()
        self.submit()
        self.pump()
        self.assertEqual(a.flow, "applying")
        self.assertTrue(a.applying_box.get_mapped())
        labels = [w.get_text() for w in a.applying_box.get_children() if isinstance(w, self.Gtk.Label)]
        self.assertEqual(labels, ["Applying…"])
        self.assertFalse(a.discard_button.get_sensitive())
        self.assert_unchanged()
        with open(os.path.join(self.tmp, "gate"), "w"):
            pass
        self.assertTrue(self.wait_for(lambda: a.flow == "applied"), self.status())
        self.assertEqual(self.status(), "Applied")
        self.assertFalse(a.model.dirty)
        self.assertFalse(a.discard_button.get_visible())
        self.assertEqual(base.parse(self.config)["hide_borders"], "true")
        self.assertEqual(a.model.saved["hide_borders"], "true")
        for call in self.calls():
            self.assertNotIn("test-password-749", " ".join(call["args"]))
            self.assertNotIn("wrong", call["args"])
            self.assertFalse(call["env_leak"])

    def test_wrong_password_when_sudo_exits_then_retry(self):
        a = self.app
        os.environ["STUB_ONE_TRY"] = "1"
        a.switches["numlock"].set_active(False)
        a.apply_button.clicked()
        self.submit("wrong")
        self.assertTrue(self.wait_for(lambda: a.flow == "wrong_password"), self.status())
        self.assertTrue(a.auth.get_visible())
        self.assert_unchanged()
        self.submit()
        self.assertTrue(self.wait_for(lambda: a.flow == "applied"), self.status())
        self.assertEqual(base.parse(self.config)["numlock"], "false")

    def test_missing_sudo_reports_failure(self):
        a = self.app
        a.switches["numlock"].set_active(False)
        a.apply_button.clicked()
        # The page and this test load separate module objects; patch the page's subprocess.
        subprocess_module = type(a).start_apply.__globals__["subprocess"]
        with mock.patch.object(subprocess_module, "Popen", side_effect=FileNotFoundError(2, "No such file or directory")):
            self.submit()
        self.assertEqual(a.flow, "failed")
        self.assertEqual(self.status(), "Failed: No such file or directory")
        self.assertTrue(a.model.dirty)
        self.assertIsNone(a.askpass_server)
        self.assert_unchanged()

    def test_page_uses_shared_implementation(self):
        a = self.app
        self.assertEqual(os.path.realpath(type(a).on_apply.__code__.co_filename),
                         os.path.realpath(os.path.join(HYPR, "ly-settings.py")))
        if self.embedded:
            self.assertIsInstance(a.win, self.dg.EmbeddedSettingsPage)
        else:
            self.assertIsInstance(a.win, self.dg.SettingsWindow)


class StandaloneApplyTest(FlowBase):
    embedded = False


class EmbeddedApplyTest(FlowBase):
    embedded = True


del FlowBase  # Run the shared tests only as standalone and embedded pages.


class BatchCliTest(base.Base):
    def test_batch_apply_is_validated_before_writing(self):
        before = base.read(self.config)
        bad = self.cli("apply", "hide_borders=true", "login_cmd=/bin/false")
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(base.read(self.config), before)
        good = self.cli("apply", "hide_borders=true", "clock=%H:%M")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(base.parse(self.config)["hide_borders"], "true")
        self.assertEqual(base.parse(self.config)["clock"], "%H:%M")
        reset = self.cli("apply", "--reset", "numlock=false")
        self.assertEqual(reset.returncode, 0, reset.stderr)
        self.assertEqual(base.parse(self.config)["hide_borders"], "false")
        self.assertEqual(base.parse(self.config + ".demiarch-overrides"), {"numlock": "false"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
