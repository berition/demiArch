#!/usr/bin/env python3
"""Regression tests for demiArch #477: toggling Automatic updates in the Updater asks
for the administrator password inline in the Updater window, the same way a normal
update does, instead of opening the separate SUDO_ASKPASS dialog.

Run with a display: xvfb-run -a python3 core/tests/test-updater-auto-auth-477.py
"""
import importlib.util
import os
import shutil
import tempfile
import time
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.normpath(os.path.join(TESTS_DIR, ".."))
UPDATER_PY = os.path.join(CORE_DIR, "desktops", "shared", "hypr", "demiarch-updater.py")

spec = importlib.util.spec_from_file_location("demiarch_updater_477", UPDATER_PY)
UPD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(UPD)

PASSWORD = "correct-horse-477"


def pump(Gtk, ms=120):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def wait_until(Gtk, pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(Gtk, 40)
        if pred():
            return True
    return pred()


# Stands in for "demiarch auto-update enable|disable". Like sudo -A it calls
# SUDO_ASKPASS when a password is needed, retries on a wrong password (3 tries),
# and treats a cancelled prompt as an authentication failure.
FAKE = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
printf '%s\n' "${SUDO_ASKPASS:-}" >> "$FAKE_ASKPASS_LOG"
mode=${FAKE_AUTH_MODE:-prompt}
if [[ $mode == prompt ]]; then
  if grep -q -- '--askpass-ipc' "$SUDO_ASKPASS"; then
    echo ipc >> "$FAKE_KIND_LOG"
  else
    echo standalone >> "$FAKE_KIND_LOG"
  fi
  ok=0
  for try in 1 2 3; do
    if ! pw=$("$SUDO_ASKPASS" "[sudo] password for tester:"); then
      echo "sudo: a password is required" >&2
      exit 1
    fi
    printf '%s\n' "$pw" >> "$FAKE_PW_LOG"
    if [[ $pw == "$FAKE_PASSWORD" ]]; then ok=1; break; fi
    echo "Sorry, try again." >&2
  done
  if (( ! ok )); then
    echo "sudo: 3 incorrect password attempts" >&2
    exit 1
  fi
fi
if [[ $1 == auto-update ]]; then
  if [[ $2 == enable ]]; then v=on; else v=off; fi
  if grep -q '^DEMIARCH_AUTO_UPDATE=' "$FAKE_STATE"; then
    sed -i "s/^DEMIARCH_AUTO_UPDATE=.*/DEMIARCH_AUTO_UPDATE=\"$v\"/" "$FAKE_STATE"
  else
    printf 'DEMIARCH_AUTO_UPDATE="%s"\n' "$v" >> "$FAKE_STATE"
  fi
fi
exit 0
'''


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display (xvfb-run)")
class AutoUpdateInlineAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-477-")
        self.state = os.path.join(self.tmp, "state.conf")
        self.cache_home = os.path.join(self.tmp, "cache")
        os.makedirs(os.path.join(self.cache_home, "demiarch"))
        self.fake = os.path.join(self.tmp, "demiarch")
        self.log = os.path.join(self.tmp, "calls.log")
        self.askpass_log = os.path.join(self.tmp, "askpass.log")
        self.kind_log = os.path.join(self.tmp, "kind.log")
        self.pw_log = os.path.join(self.tmp, "pw.log")
        self._old = {k: os.environ.get(k) for k in (
            "DEMIARCH_STATE_FILE", "XDG_CACHE_HOME", "DEMIARCH_COMMAND", "SUDO_ASKPASS",
            "FAKE_LOG", "FAKE_ASKPASS_LOG", "FAKE_KIND_LOG", "FAKE_PW_LOG", "FAKE_STATE",
            "FAKE_PASSWORD", "FAKE_AUTH_MODE",
        )}
        os.environ.update({
            "DEMIARCH_STATE_FILE": self.state,
            "XDG_CACHE_HOME": self.cache_home,
            "DEMIARCH_COMMAND": self.fake,
            "FAKE_LOG": self.log,
            "FAKE_ASKPASS_LOG": self.askpass_log,
            "FAKE_KIND_LOG": self.kind_log,
            "FAKE_PW_LOG": self.pw_log,
            "FAKE_STATE": self.state,
            "FAKE_PASSWORD": PASSWORD,
            "FAKE_AUTH_MODE": "prompt",
        })
        os.environ.pop("SUDO_ASKPASS", None)
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE)
        os.chmod(self.fake, 0o755)
        self.write_state("off")
        self.windows = []
        self.Gdk, _, self.Gtk, _ = UPD._import_gtk()

    def tearDown(self):
        for w in self.windows:
            try:
                w.request_close()
                w.win.destroy()
            except Exception:
                pass
        pump(self.Gtk, 30)
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_state(self, auto):
        with open(self.state, "w", encoding="utf-8") as fh:
            fh.write('DEMIARCH_CHANNEL="main"\nDEMIARCH_VERSION="0.1.24"\n')
            fh.write('DEMIARCH_AUTO_UPDATE="%s"\n' % auto)

    def lines(self, path):
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [line.rstrip("\n") for line in fh if line.strip()]

    def open_window(self):
        w = UPD.UpdaterWindow(anchor="center")
        self.windows.append(w)
        w.show()
        pump(self.Gtk, 100)
        return w

    def saved(self):
        return UPD.read_auto_update_status()["auto_update"]

    def prompt_visible(self, w):
        return w.auth_active and w.auth_box.get_visible() and w.auth_box.get_mapped()

    def wait_prompt(self, w):
        self.assertTrue(wait_until(self.Gtk, lambda: w.auth_active), "inline password prompt did not appear")
        pump(self.Gtk, 80)
        self.assertTrue(self.prompt_visible(w), "password prompt must be mapped inside the Updater window")
        self.assertEqual(w.stack.get_visible_child_name(), "initial")
        self.assertIs(w.auth_box.get_parent(), w.initial_box, "prompt must be on the initial page")
        children = w.initial_box.get_children()
        self.assertEqual(children.index(w.auth_box), children.index(w.auto_update_card) + 1)

    def assert_inline_only(self):
        kinds = self.lines(self.kind_log)
        self.assertTrue(kinds, "SUDO_ASKPASS was never called")
        self.assertEqual(set(kinds), {"ipc"}, "toggle must route the password prompt into the Updater window")

    def assert_settled(self, w, expect):
        self.assertTrue(wait_until(self.Gtk, lambda: not w.auto_update_busy), "toggle did not finish")
        pump(self.Gtk, 60)
        self.assertEqual(self.saved(), expect)
        self.assertEqual(w.auto_update_switch.get_active(), expect == "on")
        self.assertTrue(w.auto_update_switch.get_sensitive())
        self.assertFalse(w.auth_active)
        self.assertFalse(w.auth_box.get_visible())
        self.assertIs(w.auth_box.get_parent(), w.active_box, "password card must return to the update page")
        self.assertIsNone(w.auto_askpass_server)
        self.assertEqual(w.status_pill.get_text(), "Ready")
        self.assertEqual(w.auth_entry.get_text(), "")

    def submit(self, w, password):
        w.auth_entry.set_text(password)
        w._submit_inline_auth()
        pump(self.Gtk, 60)

    def test_toggle_on_prompts_inline_and_saves(self):
        w = self.open_window()
        self.assertFalse(w.auto_update_switch.get_active())
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.assertTrue(w.auto_update_busy)
        self.assertFalse(w.auto_update_switch.get_sensitive())
        self.assertEqual(w.auth_prompt_label.get_text(), "[sudo] password for tester:")
        self.assertFalse(w.auth_error_label.get_visible())
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        self.assertIn("On:", w.auto_update_detail.get_text())
        self.assertEqual(self.lines(self.log), ["auto-update enable"])
        self.assert_inline_only()

    def test_toggle_off_prompts_inline_and_saves(self):
        self.write_state("on")
        w = self.open_window()
        self.assertTrue(w.auto_update_switch.get_active())
        w.auto_update_switch.set_active(False)
        self.wait_prompt(w)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "off")
        self.assertEqual(self.lines(self.log), ["auto-update disable"])
        self.assert_inline_only()

    def test_cancel_button_reverts_switch(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        w.auth_cancel_btn.clicked()
        self.assert_settled(w, "off")
        self.assertFalse(w._closed)
        self.assertIn("not changed", w.auto_update_detail.get_text())
        # The revert must not start another toggle.
        pump(self.Gtk, 200)
        self.assertEqual(self.lines(self.log), ["auto-update enable"])
        self.assertFalse(w.auto_update_busy)

    def test_inline_auth_cancel_never_runs_sudo(self):
        import shlex
        from unittest import mock

        binary = os.path.join(self.tmp, "bin")
        os.mkdir(binary)
        sudo_log = os.path.join(self.tmp, "sudo.log")
        root = os.path.join(self.tmp, "root")
        os.makedirs(os.path.join(root, "bin"))

        def write(path, lines):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(["#!/usr/bin/env bash", *lines, ""]))
            os.chmod(path, 0o755)

        write(os.path.join(binary, "sudo"), [
            'echo "$*" >> "$TEST_SUDO_LOG"',
            'if [[ $1 == -n ]]; then echo "sudo: a password is required" >&2; exit 1; fi',
            'if [[ $1 == -A ]]; then',
            '  pw=$("$SUDO_ASKPASS" "password:") || exit 1',
            '  [[ $pw == "$FAKE_PASSWORD" ]] || exit 1',
            '  shift',
            '  exec "$@"',
            'fi',
            'exit 1',
        ])
        write(os.path.join(root, "bin", "demiarch"), [
            """sed -i 's/^DEMIARCH_AUTO_UPDATE=.*/DEMIARCH_AUTO_UPDATE="on"/' "$FAKE_STATE" """,
        ])
        write(self.fake, [
            "source " + shlex.quote(os.path.join(CORE_DIR, "lib", "common.sh")),
            'sudo_run_tool "$@"',
        ])
        env = {
            "PATH": binary + os.pathsep + os.environ.get("PATH", ""),
            "TEST_SUDO_LOG": sudo_log,
            "DEMIARCH_ROOT": root,
            "TMPDIR": self.tmp,
        }
        with mock.patch.dict(os.environ, env):
            w = self.open_window()
            try:
                for attempt in range(1, 4):
                    w.auto_update_switch.set_active(True)
                    self.wait_prompt(w)
                    w.auth_entry.set_text("")
                    w._submit_inline_auth()
                    pump(self.Gtk, 60)
                    self.assertTrue(w.auth_active)
                    w.auth_cancel_btn.clicked()
                    self.assert_settled(w, "off")
                    calls = self.lines(sudo_log)
                    # Only the initial non-interactive check; no authentication attempt reaches sudo.
                    self.assertEqual(len(calls), attempt, calls)
                    self.assertTrue(all(c.startswith("-n ") for c in calls), calls)

                w.auto_update_switch.set_active(True)
                self.wait_prompt(w)
                self.submit(w, PASSWORD)
                self.assert_settled(w, "on")
                calls = self.lines(sudo_log)
                self.assertEqual(sum(c.startswith("-A ") for c in calls), 1, calls)
                self.assertNotIn(PASSWORD, "\n".join(calls))
            finally:
                w.request_close()

    def test_escape_cancels_prompt_without_closing_window(self):
        self.write_state("on")
        w = self.open_window()
        w.auto_update_switch.set_active(False)
        self.wait_prompt(w)

        class Ev:
            keyval = self.Gdk.KEY_Escape

        self.assertTrue(w._on_key_press(w.win, Ev()))
        self.assert_settled(w, "on")
        self.assertFalse(w._closed, "Escape during the inline prompt must not close the Updater")
        self.assertEqual(self.lines(self.log), ["auto-update disable"])

    def test_wrong_password_shows_error_and_retry_succeeds(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.submit(w, "wrong-pass-477")
        self.assertTrue(wait_until(self.Gtk, lambda: w.auth_active and w.auth_attempt == 2))
        pump(self.Gtk, 60)
        self.assertTrue(self.prompt_visible(w))
        self.assertTrue(w.auth_error_label.get_visible())
        self.assertIn("Incorrect password", w.auth_error_label.get_text())
        self.assertEqual(w.auth_entry.get_text(), "")
        self.assertTrue(w.auto_update_busy)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        self.assertEqual(self.lines(self.pw_log), ["wrong-pass-477", PASSWORD])

    def test_empty_password_keeps_prompt_open(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        w._submit_inline_auth()
        pump(self.Gtk, 40)
        self.assertTrue(w.auth_active)
        self.assertIn("Enter your password", w.auth_error_label.get_text())
        w._cancel_inline_auth()
        self.assert_settled(w, "off")

    def test_three_wrong_passwords_revert_switch(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        for _ in range(3):
            self.assertTrue(wait_until(self.Gtk, lambda: w.auth_active))
            self.submit(w, "nope-477")
        self.assert_settled(w, "off")
        self.assertIn("not changed", w.auto_update_detail.get_text())

    def test_wrong_then_cancel_reverts_switch(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.submit(w, "wrong-pass-477")
        self.assertTrue(wait_until(self.Gtk, lambda: w.auth_active and w.auth_attempt == 2))
        w._cancel_inline_auth()
        self.assert_settled(w, "off")

    def test_already_authenticated_needs_no_prompt(self):
        os.environ["FAKE_AUTH_MODE"] = "cached"
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.assert_settled(w, "on")
        self.assertEqual(w.auth_attempt, 0)
        self.assertEqual(self.lines(self.kind_log), [])
        w.auto_update_switch.set_active(False)
        self.assert_settled(w, "off")

    def test_concurrent_toggle_update_and_channel_are_guarded(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        # Another toggle while the prompt is open is refused and starts nothing new.
        self.assertTrue(w._on_auto_update_switch(w.auto_update_switch, False))
        w.start_update()
        self.assertEqual(w.state, "initial", "Update must not start while the toggle waits for the password")
        w.channel_combo.set_active_id("staging")
        pump(self.Gtk, 60)
        self.assertFalse(w.channel_busy)
        self.assertEqual(w.channel_combo.get_active_id(), "main")
        self.assertTrue(w.auth_active, "prompt must stay open")
        self.assertEqual(self.lines(self.log), ["auto-update enable"])
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        self.assertEqual(self.lines(self.log), ["auto-update enable"])

    def test_closing_window_cancels_pending_prompt(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        server_dir = w.auto_askpass_server.tmp_dir
        w.request_close()
        self.assertTrue(w._closed)
        self.assertTrue(wait_until(self.Gtk, lambda: not w.auto_update_busy))
        self.assertEqual(self.saved(), "off")
        self.assertFalse(os.path.exists(server_dir), "askpass socket dir must be cleaned up")

    def test_password_never_reaches_argv_or_log(self):
        w = self.open_window()
        seen = []
        real_popen = UPD.subprocess.Popen
        real_run = UPD.subprocess.run

        def spy_popen(cmd, *a, **k):
            seen.append(list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)])
            return real_popen(cmd, *a, **k)

        def spy_run(cmd, *a, **k):
            seen.append(list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)])
            return real_run(cmd, *a, **k)

        UPD.subprocess.Popen = spy_popen
        UPD.subprocess.run = spy_run
        try:
            w.auto_update_switch.set_active(True)
            self.wait_prompt(w)
            wrapper = w.auto_askpass_wrapper
            with open(wrapper, encoding="utf-8") as fh:
                body = fh.read()
            self.submit(w, PASSWORD)
            self.assert_settled(w, "on")
        finally:
            UPD.subprocess.Popen = real_popen
            UPD.subprocess.run = real_run
        self.assertNotIn(PASSWORD, body)
        for cmd in seen:
            self.assertNotIn(PASSWORD, " ".join(map(str, cmd)))
        self.assertNotIn(PASSWORD, "".join(w.full_log_chunks))
        self.assertNotIn(PASSWORD, w.auto_update_detail.get_text())
        self.assertFalse(os.path.exists(wrapper))

    def test_update_inline_auth_still_uses_active_page(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        w._enter_running_view()
        w._show_inline_auth("[sudo] password for tester:", lambda ok, pw="": None)
        pump(self.Gtk, 60)
        self.assertEqual(w.stack.get_visible_child_name(), "active")
        self.assertIs(w.auth_box.get_parent(), w.active_box)
        self.assertTrue(w.auth_box.get_visible())
        w._cancel_inline_auth()

    def test_stale_queued_prompt_after_close_answers_without_error(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        w.request_close()
        self.assertTrue(w._closed)
        self.assertTrue(wait_until(self.Gtk, lambda: not w.auto_update_busy))
        replies = []
        # A prompt queued with idle_add can run after the window has closed.
        self.assertFalse(w._show_auto_update_auth("[sudo] password:", lambda ok, pw="": replies.append((ok, pw))))
        self.assertEqual(replies, [(False, "")])
        self.assertFalse(w.auth_active)

    def test_stale_queued_prompt_after_toggle_finished_answers_without_error(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        replies = []
        self.assertFalse(w._show_auto_update_auth("[sudo] password:", lambda ok, pw="": replies.append((ok, pw))))
        self.assertEqual(replies, [(False, "")])
        self.assertFalse(w.auth_active)
        self.assertFalse(w.auth_box.get_visible())
        self.assertFalse(w._hold_open)

    def assert_hold_released(self, w):
        self.assertFalse(w._hold_open, "toggle's inline prompt must release its hold when it finishes")
        self.assertFalse(w._auto_update_hold_open)
        self.assertFalse(w.hold_open)

    def test_hold_open_released_after_success(self):
        w = self.open_window()
        self.assertFalse(w._hold_open)
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.assertTrue(w._hold_open)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        self.assert_hold_released(w)

    def test_hold_open_released_after_cancel(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.assertTrue(w._hold_open)
        w.auth_cancel_btn.clicked()
        self.assert_settled(w, "off")
        self.assert_hold_released(w)

    def test_hold_open_released_after_failure(self):
        w = self.open_window()
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        for _ in range(3):
            self.assertTrue(wait_until(self.Gtk, lambda: w.auth_active))
            self.submit(w, "nope-477")
        self.assert_settled(w, "off")
        self.assertIn("not changed", w.auto_update_detail.get_text())
        self.assert_hold_released(w)

    def test_toggle_does_not_release_hold_it_did_not_take(self):
        w = self.open_window()
        # Stand in for a hold an update run already owns.
        w.set_hold_open(True)
        w.auto_update_switch.set_active(True)
        self.wait_prompt(w)
        self.assertFalse(w._auto_update_hold_open)
        self.submit(w, PASSWORD)
        self.assert_settled(w, "on")
        self.assertTrue(w._hold_open, "finishing the toggle must not drop a hold it did not take")


if __name__ == "__main__":
    unittest.main(verbosity=2)
