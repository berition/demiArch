#!/usr/bin/env python3
"""Regression tests for demiArch #401: the update channel selector lives in the
demiArch Updater, and the separate Update channel entry is gone from the Settings Hub.

Run with a display: xvfb-run -a python3 core/tests/test-updater-channel-401.py
"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.normpath(os.path.join(TESTS_DIR, ".."))
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
UPDATER_PY = os.path.join(HYPR_DIR, "demiarch-updater.py")
SETTINGS_APPS = os.path.join(CORE_DIR, "desktops", "shared", "settings-apps")


def load_updater():
    spec = importlib.util.spec_from_file_location("demiarch_updater_401", UPDATER_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


UPD = load_updater()


class ChannelHelpersTests(unittest.TestCase):
    def test_saved_channel_defaults_and_stable_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.conf")
            self.assertEqual(UPD.read_saved_channel(state), "main")
            with open(state, "w", encoding="utf-8") as fh:
                fh.write('DEMIARCH_CHANNEL="stable"\n')
            self.assertEqual(UPD.read_saved_channel(state), "main")
            with open(state, "w", encoding="utf-8") as fh:
                fh.write('DEMIARCH_CHANNEL="staging"\n')
            self.assertEqual(UPD.read_saved_channel(state), "staging")

    def test_channel_labels_follow_stable_and_staging_rules(self):
        self.assertEqual(UPD.channel_choice_label("main"), "Stable (main)")
        self.assertEqual(UPD.channel_choice_label("staging"), "Staging")
        self.assertEqual(UPD.channel_choices("main"), ["main", "staging"])
        self.assertEqual(UPD.channel_choices("other"), ["main", "staging", "other"])
        ch, _ = UPD.format_update_identity(channel="main", installed_version="1", available_version="1")
        self.assertEqual(ch, "Channel: main")
        ch, _ = UPD.format_update_identity(channel="stable", installed_version="1", available_version="1")
        self.assertEqual(ch, "Channel: main")
        ch, _ = UPD.format_update_identity(channel="staging", installed_drift="1", available_drift="2")
        self.assertEqual(ch, "Channel: staging")

    def test_adjacent_control_rule(self):
        self.assertTrue(UPD.adjacent_control_edges([["label", "switch"], ["switch", "label"]]))
        self.assertTrue(UPD.adjacent_control_edges([["combo"], ["combo"]]))
        self.assertFalse(UPD.adjacent_control_edges([["label", "combo"], ["label", "switch"]]))
        self.assertFalse(UPD.adjacent_control_edges([["label"], ["combo"]]))

    def test_settings_hub_has_no_separate_update_channel_entry(self):
        self.assertFalse(os.path.exists(os.path.join(SETTINGS_APPS, "demiarch-update-channel.desktop")))
        out = subprocess.run(
            ["bash", os.path.join(HYPR_DIR, "settings.sh"), "list"],
            capture_output=True, text=True, check=True,
        ).stdout
        ids = [line.split("\t")[0] for line in out.splitlines() if line.strip()]
        self.assertIn("update", ids)
        self.assertNotIn("update-channel", ids)


def pump(Gtk, ms=120):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def wait_until(Gtk, pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(Gtk, 40)
        if pred():
            return True
    return pred()


def control_kind(Gtk, widget):
    if isinstance(widget, Gtk.Switch):
        return "switch"
    if isinstance(widget, Gtk.ComboBox):
        return "combo"
    if isinstance(widget, Gtk.Button):
        return "button"
    return None


def card_controls(Gtk, card):
    """Control kinds in a card, top to bottom, left to right."""
    kinds = []

    def walk(widget):
        kind = control_kind(Gtk, widget)
        if kind:
            kinds.append(kind)
            return
        if isinstance(widget, Gtk.Container):
            children = widget.get_children()
            if isinstance(widget, Gtk.Box) and widget.get_orientation() == Gtk.Orientation.HORIZONTAL:
                children = sorted(children, key=lambda c: c.get_allocation().x)
            for child in children:
                walk(child)

    walk(card)
    return kinds


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display (xvfb-run)")
class UpdaterChannelWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-401-")
        self.state = os.path.join(self.tmp, "state.conf")
        self.cache_home = os.path.join(self.tmp, "cache")
        os.makedirs(os.path.join(self.cache_home, "demiarch"))
        self.cache = os.path.join(self.cache_home, "demiarch", "updates.cache")
        self.log = os.path.join(self.tmp, "calls.log")
        self.fake = os.path.join(self.tmp, "demiarch")
        self.refresh = os.path.join(self.tmp, "refresh.sh")
        self._old = {k: os.environ.get(k) for k in (
            "DEMIARCH_STATE_FILE", "XDG_CACHE_HOME", "DEMIARCH_COMMAND", "FAKE_CHANNEL_MODE",
            "FAKE_CHANNEL_LOG", "FAKE_CHANNEL_STATE",
        )}
        os.environ["DEMIARCH_STATE_FILE"] = self.state
        os.environ["XDG_CACHE_HOME"] = self.cache_home
        os.environ["DEMIARCH_COMMAND"] = self.fake
        os.environ["FAKE_CHANNEL_LOG"] = self.log
        os.environ["FAKE_CHANNEL_STATE"] = self.state
        self.write_state("main")
        self.write_cache(release=2)
        self.write_fake("ok")
        with open(self.refresh, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\nprintf 'refresh\\n' >> \"$FAKE_CHANNEL_LOG\"\n")
        os.chmod(self.refresh, 0o755)
        self.windows = []
        _, _, self.Gtk, _ = UPD._import_gtk()

    def tearDown(self):
        for w in self.windows:
            try:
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

    def write_state(self, channel):
        with open(self.state, "w", encoding="utf-8") as fh:
            fh.write('DEMIARCH_CHANNEL="%s"\nDEMIARCH_VERSION="0.1.24"\n' % channel)

    def write_cache(self, release):
        with open(self.cache, "w", encoding="utf-8") as fh:
            fh.write(
                "checked=1\n"
                "release=%d\n" % release
                + "release_state=%s\n" % ("behind" if release else "current")
                + "release_tag=v0.1.25\n"
                "pacman=0\naur=0\n"
            )

    def write_fake(self, mode):
        os.environ["FAKE_CHANNEL_MODE"] = mode
        d = chr(36)
        script = "\n".join([
            "#!/usr/bin/env bash",
            "printf '%s\\n' \"" + d + "*\" >> \"" + d + "FAKE_CHANNEL_LOG\"",
            "if [[ " + d + "1 == channel && " + d + "2 == set ]]; then",
            "  case " + d + "{FAKE_CHANNEL_MODE:-ok} in",
            "    ok)",
            "      sleep 0.4",
            "      printf 'DEMIARCH_CHANNEL=\"%s\"\\nDEMIARCH_VERSION=\"0.1.24\"\\n' \"" + d + "3\" > \"" + d + "FAKE_CHANNEL_STATE\"",
            "      echo \"update channel: " + d + "3\"",
            "      exit 0 ;;",
            "    fail)",
            "      echo \"error: could not save the update channel\" >&2",
            "      exit 1 ;;",
            "    cancel)",
            "      echo \"sudo: a password is required\" >&2",
            "      exit 1 ;;",
            "  esac",
            "fi",
            "exit 0",
            "",
        ])
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(script)
        os.chmod(self.fake, 0o755)

    def open_window(self):
        w = UPD.UpdaterWindow(refresh_cmd=[self.refresh])
        self.windows.append(w)
        w.show()
        pump(self.Gtk, 80)
        return w

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def summary_text(self, w):
        texts = []

        def walk(widget):
            if isinstance(widget, self.Gtk.Label):
                texts.append(widget.get_text())
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)

        walk(w.summary_rows_box)
        return " | ".join(texts)

    def test_selector_reads_current_channel_and_layout(self):
        self.write_state("staging")
        w = self.open_window()
        self.assertIsInstance(w.channel_combo, self.Gtk.ComboBoxText)
        self.assertEqual(w.channel_combo.get_active_id(), "staging")
        labels = [row[0] for row in w.channel_combo.get_model()]
        self.assertEqual(labels, ["Stable (main)", "Staging"])
        self.assertEqual(w.channel_label.get_text(), "Channel: staging")
        self.assertLessEqual(w.channel_detail.get_max_width_chars(), 44)

        initial = w.stack.get_child_by_name("initial")
        cards = [
            c for c in initial.get_children()
            if "demiarch-updater-card" in c.get_style_context().list_classes()
        ]
        self.assertEqual(len(cards), 4)
        self.assertIs(cards[2], w.channel_card)
        self.assertIs(cards[3], w.auto_update_card)
        kinds = [card_controls(self.Gtk, c) for c in cards]
        self.assertIn("combo", kinds[2])
        self.assertIn("switch", kinds[3])
        self.assertNotIn("switch", kinds[2])
        self.assertFalse(UPD.adjacent_control_edges(kinds), kinds)
        self.assertEqual(kinds[2][-1], "combo")

    def test_switch_runs_in_background_and_refreshes(self):
        w = self.open_window()
        self.assertEqual(w.channel_combo.get_active_id(), "main")
        self.assertIn("behind", self.summary_text(w))

        main_thread = threading.current_thread()
        seen = {}
        real_run = UPD.subprocess.run

        def spy(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and len(cmd) >= 3 and cmd[1] == "channel":
                seen["thread"] = threading.current_thread()
                seen["cmd"] = list(cmd)
            return real_run(cmd, *args, **kwargs)

        UPD.subprocess.run = spy
        try:
            started = time.monotonic()
            w.channel_combo.set_active_id("staging")
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.35)
            self.assertTrue(w.channel_busy)
            self.assertFalse(w.channel_combo.get_sensitive())
            pump(self.Gtk, 60)
            self.assertTrue(wait_until(self.Gtk, lambda: not w.channel_busy))
        finally:
            UPD.subprocess.run = real_run

        self.assertIsNot(seen.get("thread"), main_thread)
        self.assertEqual(seen.get("cmd")[1:], ["channel", "set", "staging"])
        self.assertEqual(UPD.read_saved_channel(self.state), "staging")
        self.assertEqual(w.channel_combo.get_active_id(), "staging")
        self.assertEqual(w.channel_label.get_text(), "Channel: staging")
        self.assertIn("Switched to Staging", w.channel_detail.get_text())
        self.assertIn("Follows staging", self.summary_text(w))
        self.assertTrue(w.channel_combo.get_sensitive())
        self.assertIn("refresh", self.calls())
        self.assertTrue(w.win.get_visible())

    def test_switch_back_to_stable_shows_stable_label(self):
        self.write_state("staging")
        w = self.open_window()
        w.channel_combo.set_active_id("main")
        self.assertTrue(wait_until(self.Gtk, lambda: not w.channel_busy and w.channel_current == "main"))
        self.assertEqual(w.channel_label.get_text(), "Channel: main")
        self.assertEqual(w.channel_combo.get_active_id(), "main")
        self.assertIn("behind", self.summary_text(w))

    def test_failure_and_cancel_leave_channel_unchanged(self):
        for mode, needle in (("fail", "could not save"), ("cancel", "password is required")):
            self.write_fake(mode)
            self.write_state("main")
            if os.path.exists(self.log):
                os.unlink(self.log)
            w = self.open_window()
            w.channel_combo.set_active_id("staging")
            self.assertTrue(wait_until(self.Gtk, lambda: not w.channel_busy))
            self.assertEqual(UPD.read_saved_channel(self.state), "main", mode)
            self.assertEqual(w.channel_combo.get_active_id(), "main", mode)
            self.assertEqual(w.channel_label.get_text(), "Channel: main", mode)
            detail = w.channel_detail.get_text()
            self.assertIn("was not changed", detail, mode)
            self.assertIn(needle, detail, mode)
            self.assertTrue(w.channel_combo.get_sensitive(), mode)
            self.assertTrue(w.update_btn.get_sensitive(), mode)
            self.assertNotIn("refresh", self.calls(), mode)
            w.win.destroy()
            pump(self.Gtk, 30)


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display (xvfb-run)")
class CornerUpdaterFocusOutTests(unittest.TestCase):
    """Corner (--anchor) updater must stay open while the channel dropdown, a
    channel switch, or an auto-update toggle holds focus elsewhere (#401)."""

    # Reuse the fixture helpers without re-running the inherited tests.
    setUp = UpdaterChannelWindowTests.setUp
    tearDown = UpdaterChannelWindowTests.tearDown
    write_state = UpdaterChannelWindowTests.write_state
    write_cache = UpdaterChannelWindowTests.write_cache
    write_fake = UpdaterChannelWindowTests.write_fake
    calls = UpdaterChannelWindowTests.calls

    def open_corner(self):
        w = UPD.UpdaterWindow(refresh_cmd=[self.refresh], anchor="southeast")
        self.windows.append(w)
        w.show()
        pump(self.Gtk, 120)
        self.assertEqual(w.anchor, "southeast")
        return w

    def lose_focus(self, w, wait_ms=320):
        """Focus leaves the corner updater; wait past the 120 ms close timer."""
        # Under a window manager the newly shown window holds real focus, so
        # calling _on_focus_out directly leaves has_toplevel_focus() True.
        with mock.patch.object(w.win, "has_toplevel_focus", return_value=False):
            w._on_focus_out()
            pump(self.Gtk, wait_ms)

    def write_slow_auto_fake(self):
        d = chr(36)
        script = "\n".join([
            "#!/usr/bin/env bash",
            "printf '%s\\n' \"" + d + "*\" >> \"" + d + "FAKE_CHANNEL_LOG\"",
            "if [[ " + d + "1 == auto-update ]]; then",
            "  sleep 0.6",
            "  if [[ " + d + "2 == enable ]]; then v=on; else v=off; fi",
            "  printf 'DEMIARCH_AUTO_UPDATE=\"%s\"\\n' \"" + d + "v\" >> \"" + d + "FAKE_CHANNEL_STATE\"",
            "fi",
            "exit 0",
            "",
        ])
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(script)
        os.chmod(self.fake, 0o755)

    def test_dropdown_popup_holds_corner_updater_open(self):
        w = self.open_corner()
        w.channel_combo.popup()
        pump(self.Gtk, 120)
        self.assertTrue(w.channel_combo.get_property("popup-shown"))
        self.assertTrue(w.hold_open)
        self.lose_focus(w)
        self.assertFalse(w._closed, "focus-out while the channel dropdown is open must not close the corner updater")
        w._on_outside_click()
        self.assertFalse(w._closed, "outside click while the channel dropdown is open must not close it")

        w.channel_combo.popdown()
        pump(self.Gtk, 120)
        self.assertFalse(w.channel_combo.get_property("popup-shown"))
        self.assertFalse(w.hold_open)
        self.lose_focus(w)
        self.assertTrue(w._closed, "corner updater must close on focus-out again once the dropdown is closed")

    def test_channel_switch_holds_corner_updater_open(self):
        w = self.open_corner()
        # Dropdown opens, a channel is picked: the popup closes as the switch starts.
        w.channel_combo.popup()
        pump(self.Gtk, 80)
        w.channel_combo.set_active_id("staging")
        w.channel_combo.popdown()
        pump(self.Gtk, 40)
        self.assertTrue(w.channel_busy)
        self.assertFalse(w.channel_combo.get_property("popup-shown"))
        self.assertTrue(w.hold_open, "channel switch must keep the hold after the dropdown closes")
        self.lose_focus(w)
        self.assertFalse(w._closed, "focus-out during a channel switch must not close the corner updater")
        self.assertTrue(w.channel_busy, "switch should still be running while focus is lost")

        # Update must not start while the channel is being saved.
        w.start_update()
        self.assertEqual(w.state, "initial")
        self.assertFalse(any(c.startswith("update") for c in self.calls()), self.calls())

        self.assertTrue(wait_until(self.Gtk, lambda: not w.channel_busy))
        self.assertEqual(UPD.read_saved_channel(self.state), "staging")
        self.assertFalse(w._closed, "corner updater must still be open after the channel switch saves")
        self.assertFalse(w.hold_open)
        self.lose_focus(w)
        self.assertTrue(w._closed, "corner updater must close on focus-out again after the channel switch")

    def test_auto_update_toggle_holds_corner_updater_open(self):
        self.write_slow_auto_fake()
        w = self.open_corner()
        w.auto_update_switch.set_active(True)
        pump(self.Gtk, 40)
        self.assertTrue(w.auto_update_busy)
        self.assertTrue(w.hold_open)
        self.lose_focus(w)
        self.assertFalse(w._closed, "focus-out during an auto-update toggle must not close the corner updater")
        self.assertTrue(w.auto_update_busy, "toggle should still be saving while focus is lost")

        w.start_update()
        self.assertEqual(w.state, "initial", "start_update must be ignored while the auto-update toggle saves")

        self.assertTrue(wait_until(self.Gtk, lambda: not w.auto_update_busy))
        self.assertEqual(UPD.read_auto_update_status()["auto_update"], "on")
        self.assertFalse(w._closed)
        self.assertFalse(w.hold_open)
        self.lose_focus(w)
        self.assertTrue(w._closed, "corner updater must close on focus-out again after the auto-update toggle")

    def test_releasing_one_hold_keeps_other_holds(self):
        w = self.open_corner()
        w.channel_busy = True
        w._sync_hold_open()
        w.channel_combo.popup()
        pump(self.Gtk, 80)
        w.channel_combo.popdown()
        pump(self.Gtk, 80)
        self.assertTrue(w.hold_open, "closing the dropdown must not drop the hold while a channel switch runs")
        w.set_hold_open(True)
        w.set_hold_open(False)
        self.assertTrue(w.hold_open, "clearing the update hold must not drop a channel-switch hold")
        w.auto_update_busy = True
        w.channel_busy = False
        w._sync_hold_open()
        self.assertTrue(w.hold_open, "finishing the channel switch must not drop an auto-update hold")
        self.lose_focus(w)
        self.assertFalse(w._closed)
        w.auto_update_busy = False
        w._sync_hold_open()
        self.assertFalse(w.hold_open)
        self.lose_focus(w)
        self.assertTrue(w._closed)

    def test_start_update_guarded_while_channel_busy(self):
        w = self.open_corner()
        w.channel_busy = True
        w.start_update()
        self.assertEqual(w.state, "initial")
        self.assertFalse(w._closed)
        w.channel_busy = False
        w.auto_update_busy = True
        w.start_update()
        self.assertEqual(w.state, "initial")
        w.auto_update_busy = False


class FakeBackdrop:
    def __init__(self):
        self.shown = False

    def show(self):
        self.shown = True

    def hide(self):
        self.shown = False

    def destroy(self):
        self.shown = False


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display (xvfb-run)")
class ChannelDropdownBackdropTests(unittest.TestCase):
    """Opening the channel dropdown must not unmap the blur backdrop (#452)."""

    setUp = UpdaterChannelWindowTests.setUp
    tearDown = UpdaterChannelWindowTests.tearDown
    write_state = UpdaterChannelWindowTests.write_state
    write_cache = UpdaterChannelWindowTests.write_cache
    write_fake = UpdaterChannelWindowTests.write_fake
    calls = UpdaterChannelWindowTests.calls
    open_corner = CornerUpdaterFocusOutTests.open_corner
    lose_focus = CornerUpdaterFocusOutTests.lose_focus

    def attach_backdrop(self, w):
        backdrop = FakeBackdrop()
        w._backdrop = backdrop
        w._sync_backdrop()
        self.assertTrue(backdrop.shown, "corner backdrop must be shown before the dropdown opens")
        return backdrop

    def test_dropdown_keeps_backdrop_mapped(self):
        w = self.open_corner()
        backdrop = self.attach_backdrop(w)
        w.channel_combo.popup()
        pump(self.Gtk, 120)
        self.assertTrue(w.channel_combo.get_property("popup-shown"))
        self.assertTrue(w.hold_open)
        self.assertTrue(
            backdrop.shown,
            "channel dropdown must leave the blur backdrop mapped",
        )
        w._on_outside_click()
        self.assertFalse(w._closed, "outside click while the dropdown is open must not close the updater")
        self.lose_focus(w)
        self.assertFalse(w._closed)

        w.channel_combo.popdown()
        pump(self.Gtk, 120)
        self.assertFalse(w.hold_open)
        self.assertTrue(backdrop.shown, "backdrop must stay mapped after the dropdown closes")

    def test_channel_switch_still_hides_backdrop(self):
        w = self.open_corner()
        backdrop = self.attach_backdrop(w)
        w.channel_combo.popup()
        pump(self.Gtk, 80)
        self.assertTrue(backdrop.shown)
        w.channel_combo.set_active_id("staging")
        w.channel_combo.popdown()
        pump(self.Gtk, 40)
        self.assertTrue(w.channel_busy)
        self.assertFalse(
            backdrop.shown,
            "a channel save can open a separate askpass window, so the backdrop hides",
        )
        self.assertTrue(wait_until(self.Gtk, lambda: not w.channel_busy))
        self.assertTrue(backdrop.shown, "backdrop must return after the channel save finishes")

    def test_explicit_hold_still_hides_backdrop(self):
        w = self.open_corner()
        backdrop = self.attach_backdrop(w)
        w.set_hold_open(True)
        self.assertFalse(backdrop.shown)
        w.set_hold_open(False)
        self.assertTrue(backdrop.shown)



if __name__ == "__main__":
    unittest.main()
