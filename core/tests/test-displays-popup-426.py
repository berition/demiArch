#!/usr/bin/env python3
"""Tests for demiArch #426: the Displays 'Keep these display settings?' confirmation popup.

The confirmation (countdown, Revert, Keep changes) is its own modal popup instead of an inline
banner in the Displays window. Closing it, pressing Escape, letting the countdown run out, or
closing the Displays window while it is open reverts the preview; Keep changes saves it.

GTK checks need a display: xvfb-run -a python3 core/tests/test-displays-popup-426.py
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
HYPR_DIR = os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr")
sys.path.insert(0, HYPR_DIR)

import displays  # noqa: E402

MOCK_MONITORS = [
    {
        "name": "DP-1", "description": "Dell Inc. U2723QE ABC123", "make": "Dell Inc.",
        "model": "U2723QE", "serial": "ABC123", "width": 3840, "height": 2160,
        "refreshRate": 60.0, "x": 0, "y": 0, "scale": 1.0, "transform": 0,
        "disabled": False, "focused": True, "vrr": False, "currentFormat": "XRGB8888",
        "supportsHdr": True, "colorManagementPreset": "auto", "mirrorOf": "none",
        "availableModes": ["3840x2160@60.00Hz", "1920x1080@60.00Hz"],
    },
    {
        "name": "HDMI-A-1", "description": "LG Electronics 27GL850 XYZ789",
        "make": "LG Electronics", "model": "27GL850", "serial": "XYZ789",
        "width": 2560, "height": 1440, "refreshRate": 144.0, "x": 3840, "y": 0,
        "scale": 1.0, "transform": 0, "disabled": False, "focused": False, "vrr": False,
        "currentFormat": "XRGB8888", "supportsHdr": False, "colorManagementPreset": "auto",
        "mirrorOf": "none", "availableModes": ["2560x1440@144.00Hz", "1920x1080@60.00Hz"],
    },
]


def have_display():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        return bool(Gtk.init_check()[0])
    except Exception:
        return False


HAVE_DISPLAY = have_display()


class PopupTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test-displays-popup-426-")
        self.bin_dir = os.path.join(self.tmp, "bin")
        self.home_dir = os.path.join(self.tmp, "home")
        os.makedirs(self.bin_dir)
        os.makedirs(os.path.join(self.home_dir, ".config", "hypr"))
        self.monitors_json = os.path.join(self.tmp, "monitors.json")
        self.hypr_log = os.path.join(self.tmp, "hyprctl.log")
        self.lua_path = os.path.join(self.home_dir, ".config", "hypr", "display.lua")
        with open(self.monitors_json, "w", encoding="utf-8") as fh:
            json.dump(MOCK_MONITORS, fh)
        mock = os.path.join(self.bin_dir, "hyprctl")
        with open(mock, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                'if [[ "$*" == "monitors all -j" || "$*" == "monitors -j" ]]; then\n'
                f'  cat "{self.monitors_json}"\n  exit 0\nfi\n'
                f'printf \'%s\\n\' "$*" >> "{self.hypr_log}"\nexit 0\n'
            )
        os.chmod(mock, os.stat(mock).st_mode | stat.S_IXUSR)
        for name in ("xrandr", "notify-send"):
            pth = os.path.join(self.bin_dir, name)
            with open(pth, "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\nexit 0\n")
            os.chmod(pth, os.stat(pth).st_mode | stat.S_IXUSR)
        xrdb = os.path.join(self.bin_dir, "xrdb")
        with open(xrdb, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\ncat > /dev/null\n")
        os.chmod(xrdb, os.stat(xrdb).st_mode | stat.S_IXUSR)

        self.saved_env = dict(os.environ)
        os.environ["PATH"] = f"{self.bin_dir}:{self.saved_env.get('PATH', '')}"
        os.environ["HOME"] = self.home_dir
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.home_dir, ".config")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.home_dir, ".local", "state")
        os.environ["XDG_RUNTIME_DIR"] = os.path.join(self.tmp, "run")
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
        os.environ["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "15"
        self.apps = []

    def tearDown(self):
        for app in self.apps:
            try:
                if app._tx is not None:
                    app.finish_safe_apply(keep=False)
                app._destroy_confirm_popup()
                app.win.destroy()
            except Exception:
                pass
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def gui_window(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        captured = {}
        orig_main = Gtk.main

        def fake_main():
            captured["app"] = sys._getframe(1).f_locals.get("app_win")

        Gtk.main = fake_main
        try:
            self.assertEqual(displays.run_gui(), 0)
        finally:
            Gtk.main = orig_main
        app = captured["app"]
        self.apps.append(app)
        return app

    def start_preview(self, app, scale=1.5):
        app.draft["DP-1"]["scale"] = scale
        app.on_apply(None)
        self.assertIsNotNone(app._tx)
        self.assertIsNotNone(app._confirm_popup)

    def hypr_calls(self):
        if not os.path.exists(self.hypr_log):
            return []
        with open(self.hypr_log, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def clear_hypr_log(self):
        if os.path.exists(self.hypr_log):
            os.unlink(self.hypr_log)

    def read_lua(self):
        if not os.path.exists(self.lua_path):
            return None
        with open(self.lua_path, encoding="utf-8") as fh:
            return fh.read()

    def assert_reverted(self, app):
        self.assertIsNone(app._tx)
        self.assertIsNone(app._countdown_id)
        self.assertIsNone(app._confirm_popup)
        self.assertIsNone(self.read_lua())
        calls = self.hypr_calls()
        self.assertTrue(any('output = "DP-1"' in c and "scale = 1," in c for c in calls), calls)

    def visible_dialogs(self, app):
        from gi.repository import Gtk
        return [w for w in Gtk.Window.list_toplevels()
                if isinstance(w, Gtk.Dialog) and w.get_visible()
                and w.get_transient_for() is app.win]

    def source_alive(self, source_id):
        from gi.repository import GLib
        src = GLib.MainContext.default().find_source_by_id(source_id)
        return src is not None and not src.is_destroyed()

    def pump_until(self, predicate, timeout=8.0):
        from gi.repository import GLib
        ctx = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            ctx.iteration(False)
            time.sleep(0.02)
        return predicate()


@unittest.skipUnless(HAVE_DISPLAY, "needs a display (run under xvfb-run)")
class TestConfirmPopup(PopupTestCase):
    def test_apply_opens_popup_not_inline_banner(self):
        from gi.repository import Gtk
        app = self.gui_window()
        self.assertFalse(hasattr(app, "countdown_box"))
        for child in app.win.content.get_children():
            self.assertNotIn("displays-countdown", child.get_style_context().list_classes())
        self.start_preview(app)
        dlg = app._confirm_popup
        self.assertIsInstance(dlg, Gtk.Dialog)
        self.assertIs(dlg.get_transient_for(), app.win)
        self.assertTrue(dlg.get_modal())
        self.assertTrue(dlg.get_visible())
        self.assertIsNot(dlg, app.win)
        self.assertEqual(dlg.get_title(), "Keep these display settings?")
        self.assertIn("demiarch-settings", dlg.get_style_context().list_classes())
        self.assertEqual(app.countdown_label.get_text(),
                         "Keep these display settings? Reverting in 15s…")
        self.assertEqual(app.revert_now_btn.get_label(), "Revert")
        self.assertEqual(app.keep_btn.get_label(), "Keep changes")
        self.assertTrue(app.keep_btn.is_ancestor(dlg))
        self.assertTrue(app.revert_now_btn.is_ancestor(dlg))
        self.assertFalse(app.keep_btn.is_ancestor(app.win))
        self.assertIsNotNone(app._countdown_id)
        self.assertFalse(app.apply_btn.get_sensitive())

    def test_countdown_ticks_and_times_out_to_revert(self):
        os.environ["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "3"
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        self.assertTrue(app._tick_countdown())
        self.assertEqual(app.countdown_label.get_text(),
                         "Keep these display settings? Reverting in 2s…")
        self.assertTrue(app._tick_countdown())
        self.assertEqual(app.countdown_label.get_text(),
                         "Keep these display settings? Reverting in 1s…")
        self.assertIsNotNone(app._tx)
        self.assertFalse(app._tick_countdown())
        self.assert_reverted(app)
        self.assertEqual(self.visible_dialogs(app), [])

    def test_real_timer_counts_down_and_reverts(self):
        os.environ["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "2"
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        self.assertTrue(self.pump_until(
            lambda: app.countdown_label.get_text().endswith("1s…") or app._tx is None))
        self.assertTrue(self.pump_until(lambda: app._tx is None))
        self.assert_reverted(app)

    def test_keep_saves_and_closes_popup(self):
        app = self.gui_window()
        self.start_preview(app)
        timer = app._countdown_id
        app.keep_btn.clicked()
        self.assertIsNone(app._tx)
        self.assertIsNone(app._confirm_popup)
        self.assertIsNone(app._countdown_id)
        self.assertFalse(self.source_alive(timer))
        lua = self.read_lua()
        self.assertIsNotNone(lua)
        self.assertIn("1.5", lua)
        self.assertEqual(self.visible_dialogs(app), [])

    def test_revert_button_reverts_and_closes_popup(self):
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        app.revert_now_btn.clicked()
        self.assert_reverted(app)

    def test_popup_close_button_reverts(self):
        from gi.repository import Gdk
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        timer = app._countdown_id
        # The header-bar close button sends a delete-event to the dialog.
        app._confirm_popup.emit("delete-event", Gdk.Event.new(Gdk.EventType.DELETE))
        self.assert_reverted(app)
        self.assertFalse(self.source_alive(timer))

    def test_popup_escape_reverts(self):
        from gi.repository import Gdk
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Escape
        handled = app._on_confirm_popup_key(app._confirm_popup, event)
        self.assertTrue(handled)
        self.assert_reverted(app)

    def test_popup_destroyed_externally_reverts(self):
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        app._confirm_popup.destroy()
        self.assert_reverted(app)

    def test_parent_close_reverts_and_destroys_popup(self):
        from gi.repository import Gdk
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        dlg = app._confirm_popup
        timer = app._countdown_id
        # The title-bar close button sends a delete-event to the Displays window.
        app.win.emit("delete-event", Gdk.Event.new(Gdk.EventType.DELETE))
        self.assert_reverted(app)
        self.assertFalse(dlg.get_visible())
        self.assertFalse(self.source_alive(timer))

    def test_parent_destroy_reverts_and_destroys_popup(self):
        app = self.gui_window()
        self.start_preview(app)
        self.clear_hypr_log()
        dlg = app._confirm_popup
        app.win.destroy()
        self.assertIsNone(app._tx)
        self.assertIsNone(app._confirm_popup)
        self.assertIsNone(app._countdown_id)
        self.assertFalse(dlg.get_visible())
        self.assertIsNone(self.read_lua())

    def test_apply_again_while_open_keeps_one_popup_and_timer(self):
        app = self.gui_window()
        self.start_preview(app)
        dlg = app._confirm_popup
        timer = app._countdown_id
        tx = app._tx
        app.on_apply(None)
        app.show_confirm_popup()
        self.assertIs(app._confirm_popup, dlg)
        self.assertIs(app._tx, tx)
        self.assertEqual(app._countdown_id, timer)
        self.assertEqual(len(self.visible_dialogs(app)), 1)
        # Restarting the countdown never leaves the previous timer running.
        app._start_countdown()
        self.assertNotEqual(app._countdown_id, timer)
        self.assertFalse(self.source_alive(timer))
        app.keep_btn.clicked()
        self.assertIsNone(app._countdown_id)

    def test_new_apply_after_finish_opens_fresh_popup(self):
        app = self.gui_window()
        self.start_preview(app)
        first = app._confirm_popup
        app.revert_now_btn.clicked()
        self.start_preview(app, scale=1.25)
        self.assertIsNot(app._confirm_popup, first)
        self.assertEqual(len(self.visible_dialogs(app)), 1)
        self.assertEqual(app.countdown_label.get_text(),
                         "Keep these display settings? Reverting in 15s…")
        app.keep_btn.clicked()
        self.assertIn("1.25", self.read_lua() or "")


    def _focused_label(self, dlg):
        focus = dlg.get_focus()
        return focus.get_label() if focus is not None and hasattr(focus, "get_label") else None

    def test_popup_opens_with_revert_focused_not_keep(self):
        app = self.gui_window()
        self.start_preview(app)
        dlg = app._confirm_popup
        self.assertIs(dlg.get_focus(), app.revert_now_btn, self._focused_label(dlg))
        self.assertTrue(app.revert_now_btn.is_focus())
        self.assertFalse(app.keep_btn.is_focus())
        self.assertIsNot(dlg.get_focus(), app.keep_btn)

    def test_represent_while_open_keeps_revert_focused(self):
        app = self.gui_window()
        self.start_preview(app)
        dlg = app._confirm_popup
        app.keep_btn.grab_focus()
        self.assertTrue(app.keep_btn.is_focus())
        self.start_preview(app, scale=1.25)
        self.assertIs(app._confirm_popup, dlg)
        self.assertIs(dlg.get_focus(), app.revert_now_btn, self._focused_label(dlg))
        self.assertFalse(app.keep_btn.is_focus())


class TestSourceShape(unittest.TestCase):
    def test_inline_banner_removed(self):
        with open(os.path.join(HYPR_DIR, "displays.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("countdown_box", src)
        self.assertIn("transient_for=self.win", src)


    def test_keep_button_never_grabs_focus(self):
        with open(os.path.join(HYPR_DIR, "displays.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("keep_btn.grab_focus", src)
        self.assertIn("revert_now_btn.grab_focus", src)


def _lua_rule_blocks(text):
    """Return each hl.window_rule({...}) block in file order."""
    blocks = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("hl.window_rule({"):
            block = [lines[i]]
            while not lines[i].rstrip().endswith("})") and i + 1 < len(lines):
                i += 1
                block.append(lines[i])
            blocks.append("\n".join(block))
        i += 1
    return blocks


class TestConfirmPopupRule(unittest.TestCase):
    """The popup shares org.demiarch.float with the settings windows, and GTK3 does not mark
    GTK dialogs modal, so dialogs-float never matches it. A later rule must override the
    utilities-float 45% x 55% size with a compact one."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HYPR_DIR, "rules.lua"), encoding="utf-8") as fh:
            cls.rules = fh.read()
        cls.blocks = _lua_rule_blocks(cls.rules)

    def _index(self, name):
        for i, block in enumerate(self.blocks):
            if f'name = "{name}"' in block:
                return i
        self.fail(f"rule {name} not found in rules.lua")

    def test_rule_matches_popup_class_and_title(self):
        import re
        block = self.blocks[self._index("displays-confirm-popup")]
        cls_re = re.search(r'class = "([^"]+)"', block).group(1)
        title_re = re.search(r'title = "([^"]+)"', block).group(1)
        for wm_class in ("org.demiarch.float", "demiarch-float"):
            self.assertIsNotNone(re.search(cls_re, wm_class), wm_class)
        self.assertIsNone(re.search(cls_re, "org.demiarch.floatx"))
        self.assertIsNotNone(re.search(title_re, "Keep these display settings?"))
        self.assertIsNone(re.search(title_re, "Displays"))
        self.assertIsNone(re.search(title_re, "Keep these display settings"))

    def test_rule_is_compact_floating_centered_and_not_placed(self):
        import re
        block = self.blocks[self._index("displays-confirm-popup")]
        self.assertIn("float = true", block)
        self.assertIn("center = true", block)
        self.assertIn('tag = "+no-place"', block)
        size = re.search(r"size = \{ ([^,]+), ([^}]+) \}", block)
        self.assertIsNotNone(size, block)
        for dim in size.groups():
            dim = dim.strip().strip('"')
            self.assertNotIn("monitor_", dim, "popup size must be fixed, not a monitor fraction")
            self.assertTrue(dim.isdigit(), dim)
        width, height = (int(d.strip().strip('"')) for d in size.groups())
        self.assertLessEqual(width, 600)
        self.assertLessEqual(height, 300)

    def test_rule_comes_after_utilities_float(self):
        self.assertLess(self._index("utilities-float"), self._index("displays-confirm-popup"))
        utilities = self.blocks[self._index("utilities-float")]
        self.assertIn("org.demiarch.float", utilities)


@unittest.skipUnless(HAVE_DISPLAY, "needs a display (run under xvfb-run)")
class TestHdrSdrControls(PopupTestCase):
    def test_sdr_sliders_visible_only_for_hdr(self):
        app = self.gui_window()
        app.select_monitor("DP-1")
        self.assertEqual(len(app.sdr_widgets), 4)

        def assert_visibility(expected):
            app.win.show_all()
            self.assertEqual([w.get_visible() for w in app.sdr_widgets], [expected] * 4)

        assert_visibility(False)
        for cm in ("hdr", "hdredid"):
            app.cm_combo.set_active_id(cm)
            assert_visibility(True)
            self.assertAlmostEqual(app.sdr_brightness_scale.get_value(), 1.2)
        app.sdr_brightness_scale.set_value(1.5)
        app.sdr_saturation_scale.set_value(0.75)
        self.assertEqual(app.draft["DP-1"]["sdrbrightness"], 1.5)
        self.assertEqual(app.draft["DP-1"]["sdrsaturation"], 0.75)

        app.select_monitor("HDMI-A-1")
        assert_visibility(False)
        app.select_monitor("DP-1")
        assert_visibility(True)
        self.assertAlmostEqual(app.sdr_brightness_scale.get_value(), 1.5)
        self.assertAlmostEqual(app.sdr_saturation_scale.get_value(), 0.75)

        from gi.repository import GLib

        for cm in ("hdr", "hdredid"):
            app.cm_combo.set_active_id(cm)
            assert_visibility(True)
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.01)
            color = app.cm_combo
            brightness_label, brightness, saturation_label, saturation = app.sdr_widgets
            grid = color.get_parent()
            for widget in (brightness_label, brightness, saturation_label, saturation):
                self.assertIs(widget.get_parent(), grid)
            start = grid.child_get_property(color, "top-attach")
            self.assertIs(grid.get_child_at(0, start + 1), brightness_label)
            self.assertIs(grid.get_child_at(1, start + 1), brightness)
            self.assertIs(grid.get_child_at(0, start + 2), saturation_label)
            self.assertIs(grid.get_child_at(1, start + 2), saturation)
            positions = [w.translate_coordinates(app.win, 0, 0) for w in (color, brightness, saturation)]
            self.assertEqual(positions[0][0], positions[1][0])
            self.assertEqual(positions[1][0], positions[2][0])
            self.assertLess(positions[0][1], positions[1][1])
            self.assertLess(positions[1][1], positions[2][1])

        for cm in ("auto", "srgb", "wide", "edid"):
            app.cm_combo.set_active_id("hdr")
            app.cm_combo.set_active_id(cm)
            assert_visibility(False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
