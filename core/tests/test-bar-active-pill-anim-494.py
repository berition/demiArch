#!/usr/bin/env python3
"""Active window title card expands and contracts smoothly on title changes (demiArch #494).

GTK checks need a display. Without DISPLAY or WAYLAND_DISPLAY the test re-runs itself under
xvfb-run when that is available, so core/tests/run-all.sh exercises the GTK checks too.
HOME and XDG_* are isolated in a temporary directory.
"""
import gc
import importlib.util
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
BAR_PY = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "demiarch-bar.py")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_494_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_494_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

_TMP = tempfile.mkdtemp(prefix="demiarch-test-494-")
for _key in ("HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
    os.environ[_key] = _TMP


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar_494", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()

SHORT = "Terminal"
LONG = "Brave - GitHub demiArch and a much longer window title"
VERY_LONG = "A very long window title that keeps going " * 6


class TestTitlePillWidthAnim(unittest.TestCase):
    def test_speed_matches_taskbar_card_easing(self):
        self.assertEqual(bar.TITLE_PILL_ANIM_SPEED, 10.0)
        card = bar.TaskbarCardAnim("0x1", 0)
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(0.0)
        anim.set_target(100.0)
        card.step(0.016)
        anim.step(0.016)
        self.assertAlmostEqual(anim.current, 100.0 * card.width_factor, places=6)

    def test_expand_moves_part_way_then_settles(self):
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(60.0)
        self.assertTrue(anim.set_target(240.0))
        widths = [anim.current]
        for _ in range(200):
            if not anim.step(0.016):
                break
            widths.append(anim.current)
        widths.append(anim.current)
        self.assertEqual(anim.current, 240.0)
        self.assertFalse(anim.running)
        self.assertGreater(len(widths), 5)
        self.assertTrue(all(b >= a for a, b in zip(widths, widths[1:])))
        self.assertTrue(any(60.0 < w < 240.0 for w in widths))

    def test_contract_moves_part_way_then_settles(self):
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(240.0)
        self.assertTrue(anim.set_target(60.0))
        widths = [anim.current]
        for _ in range(200):
            if not anim.step(0.016):
                break
            widths.append(anim.current)
        self.assertEqual(anim.current, 60.0)
        self.assertTrue(all(b <= a for a, b in zip(widths, widths[1:])))
        self.assertTrue(any(60.0 < w < 240.0 for w in widths))

    def test_step_matches_exponential_formula(self):
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(0.0)
        anim.set_target(100.0)
        anim.step(0.05)
        self.assertAlmostEqual(anim.current, 100.0 * (1.0 - math.exp(-0.05 * 10.0)))

    def test_retarget_continues_from_current_width(self):
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(50.0)
        anim.set_target(300.0)
        for _ in range(4):
            anim.step(0.016)
        mid = anim.current
        self.assertTrue(50.0 < mid < 300.0)
        anim.set_target(80.0)
        self.assertEqual(anim.current, mid)
        anim.step(0.016)
        self.assertLess(anim.current, mid)
        for _ in range(300):
            if not anim.step(0.016):
                break
        self.assertEqual(anim.current, 80.0)
        self.assertFalse(anim.running)

    def test_first_target_snaps_and_disabled_animation_snaps(self):
        anim = bar.TitlePillWidthAnim()
        self.assertFalse(anim.set_target(120.0))
        self.assertEqual(anim.current, 120.0)
        self.assertFalse(anim.set_target(300.0, animate=False))
        self.assertEqual(anim.current, 300.0)
        self.assertFalse(anim.running)

    def test_same_target_does_not_animate(self):
        anim = bar.TitlePillWidthAnim()
        anim.snap_to(90.0)
        self.assertFalse(anim.set_target(90.2))
        self.assertEqual(anim.current, 90.2)


class FakeSettings:
    def __init__(self, enabled):
        self.enabled = enabled

    def get_property(self, name):
        assert name == "gtk-enable-animations"
        return self.enabled


class TestAnimationToggle(unittest.TestCase):
    def test_gtk_enable_animations_is_respected(self):
        self.assertTrue(bar.title_pill_animations_enabled(FakeSettings(True)))
        self.assertFalse(bar.title_pill_animations_enabled(FakeSettings(False)))


def have_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        return None
    if not Gtk.init_check()[0]:
        return None
    return Gtk


GTK = have_gtk()


@unittest.skipIf(GTK is None, "GTK display not available")
class TestTitleCardWidget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import GLib

        cls.GLib = GLib
        GTK.main = lambda: None
        bar.record_last_action = lambda *a, **k: None
        bar.run_bar_daemon()
        apps = [o for o in gc.get_objects() if type(o).__name__ == "DemiArchBarApp"]
        assert apps, "bar app was not created"
        cls.app = apps[0]

    def setUp(self):
        self.top_w, _bot = next(iter(self.app.windows_by_monitor.pairs()))
        self.pill = self.top_w._widgets["title_box"]
        self.label = self.top_w._widgets["title"]
        self.clip = self.pill._title_clip
        self.warnings = []
        self.set_title("")
        self.pump(0.05)
        # Start each test from a settled, visible short title.
        self.pill._title_anim.initialized = True
        self.set_title(SHORT)
        self.settle()

    def pump(self, seconds=0.0):
        end = time.monotonic() + seconds
        while True:
            for _ in range(3):
                while GTK.events_pending():
                    GTK.main_iteration()
                self.GLib.MainContext.default().iteration(False)
            if time.monotonic() >= end:
                return
            time.sleep(0.004)

    def settle(self, timeout=3.0):
        end = time.monotonic() + timeout
        while self.pill._title_anim.running and time.monotonic() < end:
            self.pump(0.01)
        self.pump(0.05)

    def set_title(self, title):
        self.app.hypr.active_window_title = title
        self.app._refresh_top_left()
        self.pump(0.0)

    def width(self):
        return self.pill.get_allocation().width

    def sample(self, seconds, step=0.02):
        out = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.pump(step)
            out.append((self.width(), self.pill._title_anim.running, self.pill.get_visible()))
        return out

    def natural(self):
        return int(round(self.app._title_pill_natural_width(self.pill)))

    def test_widgets_clip_the_label(self):
        self.assertEqual(type(self.pill).__name__, "TitlePillBox")
        self.assertEqual(type(self.clip).__name__, "TitleClip")
        self.assertIs(self.label.get_parent().get_parent(), self.clip)

    def test_startup_first_title_appears_at_full_width(self):
        self.set_title("")
        self.settle()
        self.pill._title_anim.initialized = False
        self.pill._title_text = None
        self.set_title(LONG)
        self.pump(0.02)
        self.assertFalse(self.pill._title_anim.running)
        self.assertEqual(self.pill._title_anim_timer, 0)
        self.assertTrue(self.pill.get_visible())
        self.assertAlmostEqual(self.width(), self.natural(), delta=1)

    def test_expand_is_smooth_and_settles_at_natural_width(self):
        start = self.width()
        self.set_title(LONG)
        target = self.natural()
        self.assertGreater(target, start)
        samples = self.sample(0.25)
        mid = [w for w, running, _v in samples if running]
        self.assertTrue(mid, "expected intermediate frames")
        self.assertTrue(any(start < w < target for w in mid), (start, target, mid))
        self.assertTrue(all(b >= a - 1 for a, b in zip(mid, mid[1:])), mid)
        self.settle()
        self.assertAlmostEqual(self.width(), target, delta=1)
        self.assertIsNone(self.pill.anim_width)
        self.assertEqual(self.pill._title_anim_timer, 0)
        self.assertEqual(int(self.label.get_ellipsize()), 3)

    def test_contract_is_smooth_and_settles_at_natural_width(self):
        self.set_title(LONG)
        self.settle()
        start = self.width()
        self.set_title(SHORT)
        target = self.natural()
        self.assertLess(target, start)
        samples = self.sample(0.25)
        mid = [w for w, running, _v in samples if running]
        self.assertTrue(any(target < w < start for w in mid), (start, target, mid))
        self.assertTrue(all(b <= a + 1 for a, b in zip(mid, mid[1:])), mid)
        self.settle()
        self.assertAlmostEqual(self.width(), target, delta=1)
        self.assertEqual(self.label.get_text(), SHORT)

    def test_text_is_clipped_not_ellipsized_during_transition(self):
        self.set_title(LONG)
        self.settle()
        self.set_title(LONG + " extra words appended")
        self.pump(0.03)
        self.assertTrue(self.pill._title_anim.running)
        self.assertEqual(int(self.label.get_ellipsize()), 0)
        self.assertGreaterEqual(
            self.label.get_allocation().width, self.label.get_preferred_width()[1] - 1
        )
        self.settle()
        self.assertEqual(int(self.label.get_ellipsize()), 3)

    def test_rapid_switches_reuse_one_timer_and_converge(self):
        timers = set()
        for title in ("One", LONG, "3", VERY_LONG, SHORT, LONG):
            self.set_title(title)
            self.pump(0.03)
            if self.pill._title_anim_timer:
                timers.add(self.pill._title_anim_timer)
        self.assertLessEqual(len(timers), 1, timers)
        self.settle()
        self.assertEqual(self.label.get_text(), bar.truncate_title(LONG, bar.MAX_TITLE_LEN))
        self.assertAlmostEqual(self.width(), self.natural(), delta=1)
        self.assertEqual(self.pill._title_anim_timer, 0)
        self.assertFalse(self.pill._title_anim.running)

    def test_empty_title_collapses_then_hides_and_reappears_smoothly(self):
        self.set_title(LONG)
        self.settle()
        start = self.width()
        floor = self.app._title_pill_floor(self.pill)
        self.set_title("")
        samples = self.sample(0.2)
        visible_mid = [w for w, _r, vis in samples if vis]
        self.assertTrue(any(floor < w < start for w in visible_mid), visible_mid)
        self.assertTrue(all(w >= floor - 1 for w in visible_mid), visible_mid)
        self.assertEqual(self.label.get_text(), LONG)
        self.settle()
        self.assertFalse(self.pill.get_visible())
        self.assertEqual(self.pill._title_anim_timer, 0)
        self.assertEqual(self.label.get_text(), "")

        self.set_title(SHORT)
        self.assertTrue(self.pill.get_visible())
        target = self.natural()
        samples = self.sample(0.2)
        self.assertTrue(any(floor <= w < target for w, running, _v in samples if running))
        self.settle()
        self.assertAlmostEqual(self.width(), target, delta=1)

    def test_very_long_title_is_capped_and_ellipsized_when_settled(self):
        self.set_title(VERY_LONG)
        self.settle()
        shown = self.label.get_text()
        self.assertLessEqual(len(shown), bar.MAX_TITLE_LEN)
        self.assertTrue(shown.endswith("\u2026"))
        capped = self.width()
        self.set_title(VERY_LONG + " even more text that is cut off")
        self.settle()
        self.assertEqual(self.width(), capped)
        self.assertFalse(self.pill._title_anim.running)

    def test_unchanged_title_does_not_restart_animation(self):
        self.set_title(LONG)
        self.settle()
        width = self.width()
        self.app._refresh_top_left()
        self.pump(0.02)
        self.assertFalse(self.pill._title_anim.running)
        self.assertEqual(self.width(), width)

    def test_disabled_animations_snap(self):
        original = bar.title_pill_animations_enabled
        bar.title_pill_animations_enabled = lambda settings=None: False
        try:
            self.set_title(LONG)
            self.pump(0.02)
            self.assertFalse(self.pill._title_anim.running)
            self.assertEqual(self.pill._title_anim_timer, 0)
            self.assertAlmostEqual(self.width(), self.natural(), delta=1)
            self.set_title("")
            self.pump(0.02)
            self.assertFalse(self.pill.get_visible())
        finally:
            bar.title_pill_animations_enabled = original

    def test_no_negative_content_width_warnings(self):
        messages = []
        handler = self.GLib.log_set_handler(
            "Gtk",
            self.GLib.LogLevelFlags.LEVEL_WARNING | self.GLib.LogLevelFlags.LEVEL_CRITICAL,
            lambda domain, level, message, data: messages.append(message),
            None,
        )
        try:
            for title in (LONG, "", SHORT, "", VERY_LONG, ""):
                self.set_title(title)
                self.settle()
        finally:
            self.GLib.log_remove_handler("Gtk", handler)
        bad = [m for m in messages if "Negative content" in m]
        self.assertEqual(bad, [])


class TestRunnerRegistration(unittest.TestCase):
    def test_registered_in_run_all(self):
        text = Path(HERE, "run-all.sh").read_text(encoding="utf-8")
        self.assertIn("test-bar-active-pill-anim-494", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
