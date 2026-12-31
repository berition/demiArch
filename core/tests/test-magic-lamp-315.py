#!/usr/bin/env python3
"""Tests for re-enabling the magic-lamp minimize/restore animation (#315).

Covers top/bottom bar target math with multi-monitor offsets and clamping, overlay
monitor selection, clean fallbacks, watchdog timing, no_anim restore, ordering, and
the opt-out switches.
"""

import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from unittest import mock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HYPR = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr")
MAGIC_LAMP_PATH = os.path.join(HYPR, "magic-lamp.py")
MINIMIZE_SH_PATH = os.path.join(HYPR, "minimize.sh")
UNSET = 'prop = "no_anim", value = "unset"'


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp_315", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


ml = load_magic_lamp()


def inside(rect, bounds):
    return (
        rect.x >= bounds.x - 1e-6
        and rect.y >= bounds.y - 1e-6
        and rect.right <= bounds.right + 1e-6
        and rect.bottom <= bounds.bottom + 1e-6
    )


class TestTargetMath(unittest.TestCase):
    def test_monitor_logical_size_scale_and_rotation(self):
        self.assertEqual(ml.monitor_logical_size({"width": 3840, "height": 2160, "scale": 2}), (1920.0, 1080.0))
        # 90 and 270 degree transforms swap the axes.
        self.assertEqual(
            ml.monitor_logical_size({"width": 1920, "height": 1080, "scale": 1, "transform": 1}),
            (1080.0, 1920.0),
        )
        self.assertEqual(
            ml.monitor_logical_size({"width": 1920, "height": 1080, "scale": 1, "transform": 3}),
            (1080.0, 1920.0),
        )
        self.assertEqual(
            ml.monitor_logical_size({"width": 1920, "height": 1080, "scale": 1, "transform": 2}),
            (1920.0, 1080.0),
        )

    def test_bottom_pill_on_second_monitor_is_monitor_local(self):
        bounds = ml.Rect(1920, 0, 1920, 1080)
        source = ml.Rect(2120, 100, 900, 600)
        pill = ml.Rect(2700, 1044, 120, 36)
        res = ml.resolve_target(source, pill, bounds, monitor_name="DP-2", pill_monitor="DP-2")
        self.assertTrue(res["pill_used"])
        self.assertEqual(res["edge"], "bottom")
        self.assertEqual((res["local_target"].x, res["local_target"].y), (780.0, 1044.0))
        self.assertEqual((res["local_source"].x, res["local_source"].y), (200.0, 100.0))
        self.assertEqual((res["target"].x, res["target"].y), (2700.0, 1044.0))

    def test_top_pill_is_detected_as_top_edge(self):
        bounds = ml.Rect(0, -1080, 1920, 1080)  # monitor above the primary, negative offset
        source = ml.Rect(300, -900, 800, 600)
        pill = ml.Rect(800, -1080, 140, 36)
        res = ml.resolve_target(source, pill, bounds)
        self.assertEqual(res["edge"], "top")
        self.assertEqual(res["local_target"].y, 0.0)
        self.assertTrue(inside(res["local_target"], res["local_bounds"]))

    def test_missing_pill_falls_back_to_bottom_edge_center(self):
        bounds = ml.Rect(1920, 200, 1600, 900)
        source = ml.Rect(2100, 300, 700, 500)
        res = ml.resolve_target(source, None, bounds, bar_layout={"edge": "bottom", "bar_height": 40})
        self.assertFalse(res["pill_used"])
        self.assertEqual(res["edge"], "bottom")
        t = res["local_target"]
        self.assertAlmostEqual(t.cx, 800.0)
        self.assertAlmostEqual(t.bottom, 900.0)
        self.assertAlmostEqual(t.h, 40.0)
        self.assertAlmostEqual(res["target"].x, 1920 + t.x)
        self.assertAlmostEqual(res["target"].bottom, 1100.0)

    def test_missing_pill_falls_back_to_top_edge_center(self):
        bounds = ml.Rect(-1280, 0, 1280, 1024)
        source = ml.Rect(-1000, 200, 600, 400)
        res = ml.resolve_target(source, None, bounds, bar_layout={"edge": "top", "bar_height": 36})
        self.assertEqual(res["edge"], "top")
        t = res["local_target"]
        self.assertAlmostEqual(t.y, 0.0)
        self.assertAlmostEqual(t.cx, 640.0)

    def test_explicit_edge_and_left_right_fallback(self):
        bounds = ml.Rect(0, 0, 1920, 1080)
        source = ml.Rect(100, 100, 600, 400)
        left = ml.resolve_target(source, None, bounds, edge_pref="left")
        self.assertEqual(left["edge"], "left")
        self.assertAlmostEqual(left["local_target"].x, 0.0)
        right = ml.resolve_target(source, None, bounds, edge_pref="right")
        self.assertAlmostEqual(right["local_target"].right, 1920.0)
        top = ml.resolve_target(source, ml.Rect(800, 1044, 120, 36), bounds, edge_pref="top")
        self.assertEqual(top["edge"], "top")
        self.assertTrue(top["pill_used"])

    def test_pill_on_other_monitor_is_ignored(self):
        bounds = ml.Rect(1920, 0, 1920, 1080)
        source = ml.Rect(2000, 100, 800, 600)
        pill = ml.Rect(700, 1044, 120, 36)  # on DP-1
        res = ml.resolve_target(source, pill, bounds, pill_monitor="DP-1", monitor_name="DP-2")
        self.assertFalse(res["pill_used"])
        self.assertTrue(inside(res["target"], bounds))
        res2 = ml.resolve_target(source, pill, bounds)
        self.assertFalse(res2["pill_used"])

    def test_targets_and_sources_are_clamped_inside_monitor(self):
        bounds = ml.Rect(1920, 0, 1920, 1080)
        source = ml.Rect(3600, -50, 800, 600)  # partly off the right and top edges
        pill = ml.Rect(3800, 1040, 200, 80)  # hangs off the right/bottom
        res = ml.resolve_target(source, pill, bounds)
        self.assertTrue(inside(res["local_source"], res["local_bounds"]))
        self.assertTrue(inside(res["local_target"], res["local_bounds"]))
        self.assertTrue(inside(res["target"], bounds))
        # Fully outside the monitor: unusable.
        self.assertIsNone(ml.resolve_target(ml.Rect(0, 0, 100, 100), None, bounds))

    def test_bar_layout_reads_top_when_bottom_bar_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.assertEqual(ml.read_bar_layout(path)["edge"], "bottom")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"show_bottom": False, "show_top": True, "bar_height": 44}, fh)
            layout = ml.read_bar_layout(path)
            self.assertEqual(layout["edge"], "top")
            self.assertEqual(layout["bar_height"], 44.0)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("not json")
            self.assertEqual(ml.read_bar_layout(path)["edge"], "bottom")


class TestMonitorSelection(unittest.TestCase):
    def setUp(self):
        self.mons = [
            ("mon0", None, ml.Rect(0, 0, 1920, 1080)),
            ("mon1", None, ml.Rect(1920, 0, 1920, 1080)),
            ("mon2", None, ml.Rect(0, -1080, 1280, 1080)),
        ]

    def test_picks_monitor_matching_window_bounds_not_monitor_zero(self):
        pick = ml.select_overlay_monitor(self.mons, monitor_name="DP-2", bounds=ml.Rect(1920, 0, 1920, 1080))
        self.assertEqual(pick, "mon1")
        pick = ml.select_overlay_monitor(self.mons, bounds=ml.Rect(0, -1080, 1280, 1080))
        self.assertEqual(pick, "mon2")

    def test_connector_name_wins_when_available(self):
        mons = [("a", "DP-1", ml.Rect(0, 0, 1920, 1080)), ("b", "HDMI-A-1", ml.Rect(1920, 0, 1920, 1080))]
        self.assertEqual(ml.select_overlay_monitor(mons, monitor_name="HDMI-A-1"), "b")

    def test_no_guess_of_monitor_zero_when_unmatched(self):
        pick = ml.select_overlay_monitor(
            self.mons, bounds=ml.Rect(8000, 8000, 100, 100), source=ml.Rect(9000, 9000, 10, 10)
        )
        self.assertIsNone(pick)
        single = [("only", None, ml.Rect(0, 0, 1920, 1080))]
        self.assertEqual(ml.select_overlay_monitor(single, bounds=ml.Rect(5, 5, 10, 10)), "only")


class TestFallbacksAndWatchdog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: os.environ.get(k) for k in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME")}
        os.environ["XDG_RUNTIME_DIR"] = os.path.join(self.tmp.name, "run")
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.tmp.name, "config")

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_overlay_without_wayland_display_falls_back(self):
        os.environ.pop("WAYLAND_DISPLAY", None)
        image = os.path.join(self.tmp.name, "f.png")
        with open(image, "wb") as fh:
            fh.write(b"x")
        ok, reason = ml.play_gtk_overlay(
            "0xa", "minimize", ml.Rect(0, 0, 10, 10), ml.Rect(0, 20, 5, 5), image, dict(ml.DEFAULT_CONFIG)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "no_wayland_display")

    def test_overlay_with_invalid_geometry_falls_back(self):
        os.environ["WAYLAND_DISPLAY"] = "wayland-test"
        ok, reason = ml.play_gtk_overlay(
            "0xa", "restore", None, ml.Rect(0, 20, 5, 5), "/nonexistent.png", dict(ml.DEFAULT_CONFIG)
        )
        self.assertFalse(ok)
        self.assertIn(reason, ("no_frame_image", "invalid_geometry"))

    def test_overlay_unexpected_error_is_contained(self):
        orig = ml._play_gtk_overlay

        def boom(*_a, **_k):
            raise RuntimeError("boom")

        ml._play_gtk_overlay = boom
        try:
            ok, reason = ml.play_gtk_overlay(
                "0xa", "minimize", ml.Rect(0, 0, 10, 10), ml.Rect(0, 20, 5, 5), "x", dict(ml.DEFAULT_CONFIG)
            )
        finally:
            ml._play_gtk_overlay = orig
        self.assertFalse(ok)
        self.assertIn("overlay_error", reason)

    def test_watchdog_is_bounded_by_duration(self):
        self.assertAlmostEqual(ml.overlay_watchdog_seconds({"duration_ms": 260}), 2.5)
        self.assertAlmostEqual(ml.overlay_watchdog_seconds({"duration_ms": 1200}), 3.2)
        self.assertAlmostEqual(ml.overlay_watchdog_seconds({}), 3.0)
        self.assertAlmostEqual(ml.overlay_watchdog_seconds({"duration_ms": "bad"}), 3.0)
        # The watchdog plus its 1 s hard timer fits inside minimize.sh's 6 s minimize limit (#481).
        self.assertLess(ml.overlay_watchdog_seconds({"duration_ms": 1200}) + 1.0, 6.0)
        with open(MINIMIZE_SH_PATH, encoding="utf-8") as fh:
            sh = fh.read()
        self.assertIn('run_lamp 6 "$lamp"', sh)
        self.assertIn('run_lamp 8 "$lamp"', sh)
        self.assertIn("NO_ANIM_STALE_S=16", sh)

    def _cli(self, *args, env_extra=None):
        env = os.environ.copy()
        env.pop("WAYLAND_DISPLAY", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, MAGIC_LAMP_PATH, *args], env=env, capture_output=True, text=True, check=False
        )

    def test_capture_failures_exit_nonzero_and_drop_stale_frame(self):
        frame = ml.cached_frame_path("0xa")
        os.makedirs(os.path.dirname(frame), exist_ok=True)
        with open(frame, "wb") as fh:
            fh.write(b"old")
        # No Wayland display: capture fails, exits 1, and removes the stale frame.
        r = self._cli("capture", "0xa", "--rect", "10,10,100,100")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(os.path.exists(frame))
        r = self._cli("capture", "0xa")
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_animate_fallback_exits_nonzero_without_errors(self):
        r = self._cli("animate", "restore", "0xa", "--source", "10,10,100,100", "--target", "50,200,40,20")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, "")
        r = self._cli("animate", "minimize", "0xa", "--source", "10,10,100,100", "--target", "50,200,40,20")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, "")

    def test_disabled_config_makes_capture_and_animate_fall_back(self):
        cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "magic-lamp.json")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump({"enabled": False}, fh)
        self.assertEqual(self._cli("capture", "0xa", "--rect", "10,10,100,100").returncode, 1)
        r = self._cli("animate", "minimize", "0xa", "--source", "10,10,100,100", "--dry-run", "--json")
        self.assertEqual(json.loads(r.stdout)["reason"], "disabled")


MOCK_HYPRCTL = r'''#!/usr/bin/env bash
set -u
if [[ ${1:-} == -j ]]; then shift; fi
case ${1:-} in
  clients) cat "$MOCK/clients.json" ;;
  activewindow) echo '{"address":"0xa"}' ;;
  activeworkspace) echo '{"name":"1","id":1}' ;;
  dispatch)
    shift; d=$*
    echo "$(date +%s.%N) $d" >> "$MOCK/log"
    python3 - "$MOCK" "$d" <<'PYEOF'
import json, re, sys
m, d = sys.argv[1], sys.argv[2]
path = m + "/clients.json"
cl = json.load(open(path))
t = re.search(r'window\.tag\(\{ window = "address:(0x[0-9a-fA-F]+)", tag = "([-+])([^"]+)"', d)
if t:
    for c in cl:
        if c["address"] == t.group(1):
            tags = c.setdefault("tags", [])
            if t.group(2) == "+" and t.group(3) not in tags:
                tags.append(t.group(3))
            elif t.group(2) == "-" and t.group(3) in tags:
                tags.remove(t.group(3))
json.dump(cl, open(path, "w"))
PYEOF
    ;;
esac
'''


class TestMinimizeShell(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin_dir = os.path.join(self.tmp.name, "bin")
        self.mock = os.path.join(self.tmp.name, "mock")
        os.makedirs(self.bin_dir)
        os.makedirs(self.mock)
        self._write(os.path.join(self.bin_dir, "hyprctl"), MOCK_HYPRCTL)
        self.lamp = os.path.join(self.bin_dir, "stub-lamp")
        self.set_lamp(
            'echo "$*" >> "$MOCK/lamp.log"\n'
            'if [[ ${1:-} == capture ]]; then exit "${STUB_CAPTURE_EXIT:-0}"; fi\n'
            'if [[ ${1:-} == animate ]]; then\n'
            '  ready=""; prev=""\n'
            '  for a in "$@"; do [[ $prev == --ready-file ]] && ready=$a; prev=$a; done\n'
            '  if [[ -n $ready && ${STUB_READY:-1} == 1 ]]; then touch "$ready"; fi\n'
            '  exit "${STUB_ANIMATE_EXIT:-0}"\n'
            'fi\n'
            'exit 0\n'
        )
        with open(os.path.join(self.mock, "clients.json"), "w", encoding="utf-8") as fh:
            json.dump([{"address": "0xa", "workspace": {"id": 1, "name": "1"}, "tags": [],
                        "at": [120, 80], "size": [900, 600], "floating": True, "fullscreen": 0,
                        "focusHistoryID": 0}], fh)
        self.env = os.environ.copy()
        self.env.update({
            "PATH": self.bin_dir + os.pathsep + self.env.get("PATH", ""),
            "MOCK": self.mock,
            "XDG_RUNTIME_DIR": os.path.join(self.tmp.name, "run"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config"),
            "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
            "DEMIARCH_MAGIC_LAMP_BIN": self.lamp,
            "WAYLAND_DISPLAY": "wayland-test",
        })
        for k in ("DEMIARCH_MAGIC_LAMP", "DEMIARCH_MAGIC_LAMP_DISABLE"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, path, body):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\n" + body)
        os.chmod(path, 0o755)

    def set_lamp(self, body):
        self._write(self.lamp, body)

    def run_min(self, *args, timeout=15):
        return subprocess.run([MINIMIZE_SH_PATH, *args], env=self.env, capture_output=True,
                              text=True, check=False, timeout=timeout)

    @staticmethod
    def _stamp(line):
        return float(line.split(" ", 1)[0])

    def tags(self):
        with open(os.path.join(self.mock, "clients.json"), encoding="utf-8") as fh:
            return next(c for c in json.load(fh) if c["address"] == "0xa").get("tags", [])

    def log(self, name):
        path = os.path.join(self.mock, name)
        if not os.path.isfile(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def wait_for(self, pred, tries=50):
        for _ in range(tries):
            if pred():
                return True
            time.sleep(0.02)
        return pred()

    def test_default_enabled_orders_overlay_before_hide_and_restores_no_anim(self):
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn("demiarch-minimized", self.tags())
        self.wait_for(lambda: any(e.startswith("animate minimize") for e in self.log("lamp.log")))
        lamp = self.log("lamp.log")
        hypr = self.log("log")
        cap = next(i for i, e in enumerate(lamp) if e.startswith("capture 0xa"))
        anim = next(i for i, e in enumerate(lamp) if e.startswith("animate minimize 0xa"))
        self.assertLess(cap, anim)
        self.assertIn("--ready-file", lamp[anim])
        tag = next(i for i, e in enumerate(hypr) if "+demiarch-minimized" in e)
        on = next(i for i, e in enumerate(hypr) if 'prop = "no_anim", value = "1"' in e)
        self.assertTrue(self.wait_for(lambda: any(UNSET in e for e in self.log("log"))))
        hypr = self.log("log")
        off = next(i for i, e in enumerate(hypr) if UNSET in e)
        self.assertLess(on, tag)
        self.assertLess(tag, off)
        # Released only after the overlay finished plus the settle delay, never with "0".
        self.assertGreaterEqual(self._stamp(hypr[off]) - self._stamp(hypr[tag]), 0.1)
        self.assertFalse(any('value = "0"' in e for e in hypr))

        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("demiarch-minimized", self.tags())
        self.assertTrue(self.wait_for(lambda: sum(UNSET in e for e in self.log("log")) == 2))
        hypr = self.log("log")
        rest = next(i for i, e in enumerate(self.log("lamp.log")) if e.startswith("animate restore 0xa"))
        self.assertGreaterEqual(rest, 0)
        untag = max(i for i, e in enumerate(hypr) if "-demiarch-minimized" in e)
        ons = [i for i, e in enumerate(hypr) if 'prop = "no_anim", value = "1"' in e]
        offs = [i for i, e in enumerate(hypr) if UNSET in e]
        self.assertEqual(len(ons), 2)
        self.assertEqual(len(offs), 2)
        self.assertLess(ons[1], untag)
        self.assertLess(untag, offs[1])
        self.assertFalse(any('value = "0"' in e for e in hypr))

    def test_failed_capture_skips_overlay_and_no_anim(self):
        self.env["STUB_CAPTURE_EXIT"] = "1"
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")
        self.assertIn("demiarch-minimized", self.tags())
        time.sleep(0.2)
        self.assertFalse(any(e.startswith("animate") for e in self.log("lamp.log")))
        self.assertFalse(any("no_anim" in e for e in self.log("log")))
        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("demiarch-minimized", self.tags())

    def test_overlay_that_never_paints_does_not_suppress_and_window_is_minimized(self):
        self.env["STUB_READY"] = "0"
        self.env["STUB_ANIMATE_EXIT"] = "1"
        started = time.time()
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.time() - started, 3.0)
        self.assertIn("demiarch-minimized", self.tags())
        self.assertFalse(any("no_anim" in e for e in self.log("log")))

    def test_failed_restore_overlay_still_restores_window(self):
        self.run_min("minimize", "0xa")
        self.env["STUB_ANIMATE_EXIT"] = "1"
        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("demiarch-minimized", self.tags())
        hypr = self.log("log")
        # Restore overlay failed, so no_anim is not touched for the restore.
        self.assertEqual(sum('value = "1"' in e and "no_anim" in e for e in hypr), 1)

    def test_hung_capture_is_bounded_and_window_minimized(self):
        self.set_lamp('echo "$*" >> "$MOCK/lamp.log"\nif [[ ${1:-} == capture ]]; then sleep 30; fi\nexit 0\n')
        started = time.time()
        r = self.run_min("minimize", "0xa", timeout=12)
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.time() - started, 6.0)
        self.assertIn("demiarch-minimized", self.tags())
        self.assertFalse(any(e.startswith("animate") for e in self.log("lamp.log")))

    def test_hung_restore_overlay_is_bounded_and_window_restored(self):
        self.run_min("minimize", "0xa")
        self.set_lamp('echo "$*" >> "$MOCK/lamp.log"\nif [[ ${1:-} == animate ]]; then sleep 30; fi\nexit 0\n')
        started = time.time()
        r = self.run_min("restore", "0xa", timeout=12)
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.time() - started, 6.0)
        self.assertNotIn("demiarch-minimized", self.tags())

    def _assert_not_spawned(self):
        r1 = self.run_min("minimize", "0xa")
        r2 = self.run_min("restore", "0xa")
        self.assertEqual((r1.returncode, r2.returncode), (0, 0))
        self.assertEqual(r1.stderr + r2.stderr, "")
        time.sleep(0.2)
        self.assertEqual(self.log("lamp.log"), [])
        self.assertFalse(any("no_anim" in e for e in self.log("log")))
        self.assertNotIn("demiarch-minimized", self.tags())

    def test_opt_out_env_zero(self):
        self.env["DEMIARCH_MAGIC_LAMP"] = "0"
        self._assert_not_spawned()

    def test_opt_out_disable_env(self):
        self.env["DEMIARCH_MAGIC_LAMP_DISABLE"] = "1"
        self._assert_not_spawned()

    def test_opt_out_config_enabled_false(self):
        cfg = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "magic-lamp.json")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump({"enabled": False}, fh)
        self._assert_not_spawned()

    def test_disable_env_overrides_env_one(self):
        self.env["DEMIARCH_MAGIC_LAMP"] = "1"
        self.env["DEMIARCH_MAGIC_LAMP_DISABLE"] = "1"
        self._assert_not_spawned()


RESTORE_HOLD_STUB = r'''
echo "$*" >> "$MOCK/lamp.log"
if [[ ${1:-} == capture ]]; then exit "${STUB_CAPTURE_EXIT:-0}"; fi
if [[ ${1:-} == animate ]]; then
  ready=""; done_f=""; hold_f=""; prev=""
  for a in "$@"; do
    [[ $prev == --ready-file ]] && ready=$a
    [[ $prev == --done-file ]] && done_f=$a
    [[ $prev == --hold-file ]] && hold_f=$a
    prev=$a
  done
  if [[ -n $ready && ${STUB_READY:-1} == 1 ]]; then touch "$ready"; fi
  if [[ ${2:-} == minimize ]]; then sleep "${STUB_MIN_SLEEP:-0}"; exit 0; fi
  if [[ -n ${STUB_RESTORE_EXIT:-} ]]; then exit "$STUB_RESTORE_EXIT"; fi
  sleep "${STUB_RESTORE_DELAY:-0.2}"
  [[ -n $done_f ]] && touch "$done_f"
  n=0
  while [[ -n $hold_f ]] && (( n < 300 )); do
    if [[ -e $hold_f ]]; then echo "$(date +%s.%N) hold-seen" >> "$MOCK/events"; exit 0; fi
    sleep 0.01; n=$(( n + 1 ))
  done
  echo "$(date +%s.%N) hold-timeout" >> "$MOCK/events"
fi
exit 0
'''


class TestNoAnimSuppression(TestMinimizeShell):
    def events(self):
        return self.log("events")

    def no_anim_log(self):
        return [e for e in self.log("log") if "no_anim" in e]

    def record_dir(self):
        return os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch", "magic-lamp", "no-anim")

    def write_record(self, address, owner, releaser, started):
        os.makedirs(self.record_dir(), exist_ok=True)
        with open(os.path.join(self.record_dir(), address), "w", encoding="utf-8") as fh:
            fh.write(f"tok.{address} {owner} {releaser} {started}\n")

    def add_window(self, address):
        path = os.path.join(self.mock, "clients.json")
        with open(path, encoding="utf-8") as fh:
            cl = json.load(fh)
        cl.append(dict(cl[0], address=address, tags=[]))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cl, fh)

    def tags_of(self, address):
        with open(os.path.join(self.mock, "clients.json"), encoding="utf-8") as fh:
            return next(c for c in json.load(fh) if c["address"] == address).get("tags", [])

    def unset_for(self, address):
        return [e for e in self.no_anim_log() if UNSET in e and f"address:{address}" in e]

    def test_release_uses_unset_and_waits_for_overlay_to_exit(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.env["STUB_MIN_SLEEP"] = "0.6"
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        # The overlay is still running after minimize.sh returned: no_anim stays suppressed.
        time.sleep(0.3)
        log = self.no_anim_log()
        self.assertEqual(len(log), 1, log)
        self.assertIn('value = "1"', log[0])
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 1, tries=150))
        log = self.no_anim_log()
        self.assertEqual(len(log), 2, log)
        self.assertIn(UNSET, log[1])
        self.assertGreaterEqual(self._stamp(log[1]) - self._stamp(log[0]), 0.6)
        self.assertFalse(any('value = "0"' in e for e in log))
        self.assertTrue(self.wait_for(lambda: not os.path.exists(os.path.join(self.record_dir(), "0xa"))))

    def test_restore_shows_window_before_releasing_hold(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.assertEqual(self.run_min("minimize", "0xa").returncode, 0)
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 1))
        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertNotIn("demiarch-minimized", self.tags())
        rest = next(e for e in self.log("lamp.log") if e.startswith("animate restore 0xa"))
        for flag in ("--done-file", "--hold-file", "--hold-timeout-ms"):
            self.assertIn(flag, rest)
        self.assertTrue(self.wait_for(lambda: any("hold-seen" in e for e in self.events())))
        self.assertFalse(any("hold-timeout" in e for e in self.events()))
        hypr = self.log("log")
        untag = max(i for i, e in enumerate(hypr) if "-demiarch-minimized" in e)
        ons = [i for i, e in enumerate(hypr) if 'value = "1"' in e and "no_anim" in e]
        self.assertEqual(len(ons), 2)
        # Suppressed before the live window is shown.
        self.assertLess(ons[1], untag)
        held = self._stamp(next(e for e in self.events() if "hold-seen" in e))
        # The hold is released only after the window was shown.
        self.assertGreaterEqual(held, self._stamp(hypr[untag]))
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 2))
        release = self.unset_for("0xa")[1]
        self.assertGreaterEqual(self._stamp(release), held)

    def test_restore_overlay_failing_before_final_frame_does_not_suppress(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.run_min("minimize", "0xa")
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 1))
        self.env["STUB_RESTORE_EXIT"] = "1"
        started = time.time()
        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.time() - started, 3.0)
        self.assertNotIn("demiarch-minimized", self.tags())
        time.sleep(0.4)
        self.assertEqual(len([e for e in self.no_anim_log() if 'value = "1"' in e]), 1)
        # The hold file is still written so nothing can stay held.
        self.assertTrue(os.path.exists(os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch", "magic-lamp", "hold-0xa")))

    def test_older_releaser_does_not_clear_newer_suppression(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.env["STUB_MIN_SLEEP"] = "0.8"
        self.run_min("minimize", "0xa")
        # Restore the same window while the minimize overlay (and its releaser) is still pending.
        self.env["STUB_RESTORE_DELAY"] = "0.1"
        self.run_min("restore", "0xa")
        self.assertNotIn("demiarch-minimized", self.tags())
        log_at_restore = self.no_anim_log()
        ons = [e for e in log_at_restore if 'value = "1"' in e]
        self.assertEqual(len(ons), 2, log_at_restore)
        # The restore overlay holds its final frame until minimize.sh writes the hold file and
        # then exits, so the restore suppression is released shortly after restore returns.
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) >= 1, tries=150))
        first_unset = self._stamp(self.unset_for("0xa")[0])
        # The older minimize releaser fires when its overlay ends (~0.8 s after minimize) plus
        # the settle delay; it must not release the restore's suppression.
        time.sleep(1.2)
        unsets = self.unset_for("0xa")
        self.assertEqual(len(unsets), 1, self.no_anim_log())
        self.assertEqual(self._stamp(unsets[0]), first_unset)
        hypr = self.log("log")
        untag = self._stamp(hypr[max(i for i, e in enumerate(hypr) if "-demiarch-minimized" in e)])
        self.assertGreaterEqual(first_unset, untag)

    def test_delayed_releaser_waits_for_no_anim_lock(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.env["STUB_MIN_SLEEP"] = "0.8"
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        record = os.path.join(self.record_dir(), "0xa")
        self.assertTrue(os.path.exists(record))
        lock_path = os.path.join(self.record_dir(), ".lock")
        # Hold .lock from another process while the overlay is still running, so the delayed
        # releaser reaches its release step while the lock is contended.
        holder = open(lock_path, "a", encoding="utf-8")
        fcntl.flock(holder, fcntl.LOCK_EX)
        try:
            with open(lock_path, "a", encoding="utf-8") as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Overlay ends (~0.8 s) plus the settle delay: the releaser must now be waiting.
            time.sleep(1.8)
            self.assertTrue(os.path.exists(record), "releaser removed the record without .lock")
            self.assertEqual(self.unset_for("0xa"), [], self.no_anim_log())
        finally:
            fcntl.flock(holder, fcntl.LOCK_UN)
            holder.close()
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 1, tries=150),
                        self.no_anim_log())
        self.assertTrue(self.wait_for(lambda: not os.path.exists(record)))
        # The lock is free again once the releaser finished (it unlocks just after removing
        # the record, so poll briefly).
        def lock_free():
            with open(lock_path, "a", encoding="utf-8") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                fcntl.flock(probe, fcntl.LOCK_UN)
                return True
        self.assertTrue(self.wait_for(lock_free), "releaser did not release .lock")

    def test_stale_records_respect_age_even_when_pid_was_reused(self):
        self.env["DEMIARCH_MAGIC_LAMP"] = "0"
        self.add_window("0xb")
        self.add_window("0xc")
        self.add_window("0xd")
        now = int(time.time())
        live = str(os.getpid())
        dead = subprocess.Popen(["true"])
        dead.wait()
        # 0xb: old record whose owner PID is alive again (reused) -> stale by age.
        self.write_record("0xb", live, 0, now - 60)
        # 0xc: recent record whose owner and releaser are gone -> stale.
        self.write_record("0xc", dead.pid, 0, now)
        # 0xd: recent record with a live owner -> kept.
        self.write_record("0xd", live, 0, now)

        def minimized_noop():
            # "adopt" runs recovery without touching windows' minimize state here.
            return self.run_min("adopt")

        r = minimized_noop()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.unset_for("0xb")), 1, self.no_anim_log())
        self.assertEqual(len(self.unset_for("0xc")), 1, self.no_anim_log())
        self.assertEqual(self.unset_for("0xd"), [])
        self.assertFalse(os.path.exists(os.path.join(self.record_dir(), "0xb")))
        self.assertFalse(os.path.exists(os.path.join(self.record_dir(), "0xc")))
        self.assertTrue(os.path.exists(os.path.join(self.record_dir(), "0xd")))

    def test_concurrent_windows_release_independently(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        self.add_window("0xb")
        self.env["STUB_MIN_SLEEP"] = "0.3"
        self.run_min("minimize", "0xa")
        self.run_min("minimize", "0xb")
        self.assertIn("demiarch-minimized", self.tags_of("0xa"))
        self.assertIn("demiarch-minimized", self.tags_of("0xb"))
        self.assertTrue(self.wait_for(lambda: self.unset_for("0xa") and self.unset_for("0xb"), tries=150))
        time.sleep(0.3)
        self.assertEqual(len(self.unset_for("0xa")), 1)
        self.assertEqual(len(self.unset_for("0xb")), 1)
        self.run_min("restore", "0xb")
        self.assertNotIn("demiarch-minimized", self.tags_of("0xb"))
        self.assertIn("demiarch-minimized", self.tags_of("0xa"))
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xb")) == 2, tries=150))
        self.assertEqual(len(self.unset_for("0xa")), 1)

    def test_restore_of_closed_window_leaves_no_record(self):
        r = self.run_min("restore", "0xdead")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.no_anim_log(), [])
        d = self.record_dir()
        self.assertFalse(os.path.isdir(d) and [f for f in os.listdir(d) if f.startswith("0x")])

    def test_killed_minimize_releases_no_anim_on_signal(self):
        self.set_lamp(RESTORE_HOLD_STUB)
        # Slow the tag dispatch down so minimize.sh can be killed after it suppressed no_anim
        # but before it handed the window to the delayed releaser.
        mock = os.path.join(self.bin_dir, "hyprctl")
        with open(mock, encoding="utf-8") as fh:
            body = fh.read()
        body = body.replace('    shift; d=$*\n', '    shift; d=$*\n    [[ $d == *window.tag* && -n ${MOCK_TAG_SLEEP:-} ]] && sleep "$MOCK_TAG_SLEEP"\n', 1)
        with open(mock, "w", encoding="utf-8") as fh:
            fh.write(body)
        self.env["MOCK_TAG_SLEEP"] = "3"
        proc = subprocess.Popen([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertTrue(self.wait_for(lambda: any('value = "1"' in e for e in self.no_anim_log())))
        self.assertEqual(self.unset_for("0xa"), [])
        proc.terminate()
        proc.communicate(timeout=10)
        self.assertTrue(self.wait_for(lambda: len(self.unset_for("0xa")) == 1), self.no_anim_log())
        self.assertFalse(os.path.exists(os.path.join(self.record_dir(), "0xa")))


class TestMagicLampHandshakeCli(unittest.TestCase):
    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, MAGIC_LAMP_PATH, *args], capture_output=True,
                              text=True, check=False, timeout=20, env=env)

    def test_animate_help_lists_handshake_flags(self):
        r = self.run_cli("animate", "--help")
        self.assertEqual(r.returncode, 0)
        for flag in ("--done-file", "--hold-file", "--hold-timeout-ms", "--ready-file"):
            self.assertIn(flag, r.stdout)

    def test_parser_defaults_and_values(self):
        parser = ml.build_parser()
        args = parser.parse_args(["animate", "restore", "0xa"])
        self.assertIsNone(args.done_file)
        self.assertIsNone(args.hold_file)
        self.assertEqual(args.hold_timeout_ms, ml.HOLD_TIMEOUT_MS)
        args = parser.parse_args(["animate", "restore", "0xa", "--done-file", "d", "--hold-file", "h",
                                  "--hold-timeout-ms", "400"])
        self.assertEqual((args.done_file, args.hold_file, args.hold_timeout_ms), ("d", "h", 400))

    def test_dry_run_accepts_handshake_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env.update({"XDG_RUNTIME_DIR": tmp, "XDG_CONFIG_HOME": os.path.join(tmp, "c")})
            env.pop("DEMIARCH_MAGIC_LAMP", None)
            r = self.run_cli("animate", "restore", "0xa", "--source", "10,10,100,100",
                             "--target", "50,500,40,20", "--dry-run", "--json",
                             "--done-file", os.path.join(tmp, "done"),
                             "--hold-file", os.path.join(tmp, "hold"),
                             "--hold-timeout-ms", "300", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(json.loads(r.stdout).get("ok", True))

    def test_overlay_draws_final_frame_then_signals_done_and_holds(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        draw = src[src.index("def on_draw("):src.index('win.connect("draw", on_draw)')]
        self.assertIn('state["ending"] and not state["final_drawn"]', draw)
        final = src[src.index("def on_final_drawn():"):src.index("def on_hold_tick():")]
        self.assertIn("_signal_ready_file(done_file)", final)
        self.assertIn("state[\"holding\"] = True", final)
        hold = src[src.index("def on_hold_tick():"):src.index("def on_watchdog():")]
        self.assertIn("os.path.exists(hold_file)", hold)
        self.assertIn("HoldSettle(hold_deadline[0], settle_ms)", final)
        self.assertIn("settle.step(", hold)
        tick = src[src.index("def on_tick():"):src.index("def finish_after_final():")]
        # The tick that reaches the end queues one more draw instead of quitting at once.
        self.assertIn("win.queue_draw()", tick)
        # Progress follows the frame clock's frame time (#481).
        self.assertIn("frame_clock_seconds(frame_clock_holder[0]) - start_time[0]", tick)
        self.assertIn("start_time[0] = frame_clock_seconds(frame_clock_holder[0])", draw)
        self.assertNotIn("quit_loop()\n                return False\n            return True", tick)


class TestHoldSettle(unittest.TestCase):
    def test_default_settle_and_cli(self):
        self.assertEqual(ml.HANDOFF_SETTLE_MS, 120)
        parser = ml.build_parser()
        self.assertEqual(parser.parse_args(["animate", "restore", "0xa"]).hold_settle_ms, 120)
        args = parser.parse_args(["animate", "restore", "0xa", "--hold-settle-ms", "200"])
        self.assertEqual(args.hold_settle_ms, 200)
        self.assertEqual(ml.clamp_hold_settle_ms(-5), 0)
        self.assertEqual(ml.clamp_hold_settle_ms(99999), ml.HANDOFF_SETTLE_MAX_MS)
        self.assertEqual(ml.clamp_hold_settle_ms("bad"), 120)

    def test_final_frame_is_held_until_settle_expires(self):
        s = ml.HoldSettle(deadline=11.0, settle_ms=120)
        self.assertFalse(s.step(10.0, False))
        self.assertFalse(s.settling)
        # Release does not close on the same tick.
        self.assertFalse(s.step(10.1, True))
        self.assertTrue(s.settling)
        now = 10.1
        closed_at = None
        for _ in range(40):
            now += 0.015
            if s.step(now, True):
                closed_at = now
                break
        self.assertIsNotNone(closed_at)
        self.assertGreaterEqual(closed_at - 10.1, 0.12 - 1e-9)
        self.assertLess(closed_at - 10.1, 0.12 + ml.HANDOFF_SETTLE_SLACK_S)

    def test_settle_outlives_hold_deadline(self):
        s = ml.HoldSettle(deadline=1.0, settle_ms=120)
        self.assertFalse(s.step(0.99, True))
        self.assertFalse(s.step(1.02, True))

    def test_settle_needs_minimum_frames(self):
        s = ml.HoldSettle(deadline=5.0, settle_ms=10, min_frames=3)
        s.step(0.0, True)
        self.assertFalse(s.step(0.02, True))
        self.assertFalse(s.step(0.03, True))
        self.assertTrue(s.step(0.04, True))

    def test_timeout_and_zero_settle_close_at_once(self):
        self.assertTrue(ml.HoldSettle(deadline=1.0).step(1.0, False))
        self.assertTrue(ml.HoldSettle(deadline=1.0, settle_ms=0).step(0.5, True))

    def test_overlay_wires_settle(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        hold = src[src.index("def on_hold_tick():"):src.index("def on_watchdog():")]
        self.assertIn("settle.step(time.monotonic(), os.path.exists(hold_file))", hold)
        self.assertIn("win.queue_draw()", hold)
        self.assertIn("HoldSettle(hold_deadline[0], settle_ms)", src)
        self.assertIn("watchdog_s += settle_ms / 1000.0 + HANDOFF_SETTLE_SLACK_S", src)
        self.assertIn("hold_settle_ms=clamp_hold_settle_ms(", src)

    def test_restore_bounds_cover_settle(self):
        worst = (ml.overlay_watchdog_seconds({"duration_ms": 1200}) + ml.HOLD_TIMEOUT_MS / 1000.0
                 + ml.HANDOFF_SETTLE_MAX_MS / 1000.0 + ml.HANDOFF_SETTLE_SLACK_S + 1.0)
        self.assertLess(worst, 8.0)
        with open(MINIMIZE_SH_PATH, encoding="utf-8") as fh:
            sh = fh.read()
        self.assertIn("local n=0 limit=160", sh)
        self.assertIn('run_lamp 8 "$lamp"', sh)


class TestBorderCapture(TestMinimizeShell):
    def setUp(self):
        super().setUp()
        body = MOCK_HYPRCTL.replace("  clients)", """  getoption)
    if [[ -f $MOCK/options.json ]]; then
      jq -c --arg k "$2" '.[$k] // empty' "$MOCK/options.json" | grep . || echo "no such option"
    else echo "no such option"; fi ;;
  monitors) cat "$MOCK/monitors.json" 2>/dev/null ;;
  clients)""", 1)
        self._write(os.path.join(self.bin_dir, "hyprctl"), body)
        self.client(monitor=0)
        self.write_json("monitors.json", [{"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080,
                                           "scale": 1, "transform": 0}])
        self.options({"general:border_size": {"int": 3}, "decoration:rounding": {"int": 7},
                      "decoration:rounding_power": {"float": 10.0},
                      "plugin:borders-plus-plus:add_borders": {"int": 1},
                      "plugin:borders-plus-plus:border_size_1": {"int": -1},
                      "plugin:borders-plus-plus:natural_rounding": {"bool": True}})

    def write_json(self, name, data):
        with open(os.path.join(self.mock, name), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def options(self, opts):
        self.write_json("options.json", opts)

    def client(self, **fields):
        path = os.path.join(self.mock, "clients.json")
        with open(path, encoding="utf-8") as fh:
            cl = json.load(fh)
        cl[0].update(fields)
        self.write_json("clients.json", cl)

    def cycle(self):
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.wait_for(lambda: any(e.startswith("animate minimize") for e in self.log("lamp.log")))
        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.wait_for(lambda: any(e.startswith("animate restore") for e in self.log("lamp.log")))
        lamp = self.log("lamp.log")
        get = lambda p: next(e for e in lamp if e.startswith(p))
        return get("capture"), get("animate minimize"), get("animate restore")

    def test_expands_by_border_and_borders_plus_plus(self):
        cap, mn, rs = self.cycle()
        self.assertIn("--rect 114,74,912,612", cap)
        for line in (mn, rs):
            self.assertIn("--source 114,74,912,612", line)
            self.assertIn("--outer-rounding 38 --rounding-power 10", line)
            self.assertNotIn("--corner-clip", line)
        frames = os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch", "minimized-frames")
        if os.path.exists(frames):
            with open(frames, encoding="utf-8") as fh:
                self.assertEqual(fh.read().strip(), "")

    def test_without_borders_plus_plus(self):
        self.options({"general:border_size": {"int": 2}, "decoration:rounding": {"int": 8}})
        cap, mn, _ = self.cycle()
        self.assertIn("--rect 118,78,904,604", cap)
        self.assertIn("--outer-rounding 10 --rounding-power 2", mn)

    def test_clamped_to_scaled_monitor(self):
        self.write_json("monitors.json", [{"id": 0, "x": 100, "y": 0, "width": 3840, "height": 2160,
                                           "scale": 2, "transform": 0}])
        self.client(at=[102, 0], size=[1918, 1080])
        cap, mn, rs = self.cycle()
        self.assertIn("--rect 100,0,1920,1080", cap)
        for line in (mn, rs):
            self.assertIn("--source 100,0,1920,1080", line)
            self.assertIn("--corner-clip 4,6,6,6", line)

    def test_failed_or_zero_options_fall_back(self):
        for opts in ({}, {"general:border_size": {"int": 0}, "decoration:rounding": {"int": 0}}):
            open(os.path.join(self.mock, "lamp.log"), "w").close()
            self.options(opts)
            cap, mn, rs = self.cycle()
            self.assertIn("--rect 120,80,900,600", cap)
            for line in (mn, rs):
                self.assertIn("--source 120,80,900,600", line)
                self.assertNotIn("--outer-rounding", line)

    def test_borders_config_off(self):
        cfg_dir = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch")
        os.makedirs(cfg_dir)
        with open(os.path.join(cfg_dir, "magic-lamp.json"), "w", encoding="utf-8") as fh:
            json.dump({"borders": False}, fh)
        cap, mn, _ = self.cycle()
        self.assertIn("--rect 120,80,900,600", cap)
        self.assertNotIn("--outer-rounding", mn)

    def test_game_keeps_border_without_rounding(self):
        self.client(tags=["game*"])
        cap, mn, _ = self.cycle()
        self.assertIn("--rect 114,74,912,612", cap)
        self.assertNotIn("--outer-rounding", mn)


# Run only the border tests, not the inherited ones again.
for _name in [n for n in dir(TestMinimizeShell) if n.startswith("test_")]:
    setattr(TestBorderCapture, _name, None)


class TestEnvironmentOverrides(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": os.path.join(tmp, "run"),
            "XDG_CONFIG_HOME": os.path.join(tmp, "config"),
            "XDG_STATE_HOME": os.path.join(tmp, "state"),
        }))
        self.set_env({})
        self.client = {
            "address": "0xa", "mapped": True, "hidden": False, "at": [100, 80],
            "size": [900, 600], "workspace": {"id": 1, "name": "1"}, "monitor": 0,
            "class": "firefox", "initialClass": "firefox", "pid": 42, "xwayland": False,
        }

        def hyprctl(cmd, timeout=0.35):
            if cmd == ["clients"]:
                return [self.client]
            if cmd == ["monitors"]:
                return [{"id": 0, "name": "MOCK-1", "x": 0, "y": 0, "width": 1920,
                         "height": 1080, "scale": 1, "activeWorkspace": {"id": 1, "name": "1"}}]
            if cmd == ["getoption", "animations:enabled"]:
                return {"bool": True}
            return None

        def capture(address, rect, output_path=None, **kw):
            out = output_path or ml.cached_frame_path(address)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as fh:
                fh.write(b"png")
            return True, out, "grim"

        self.stack.enter_context(mock.patch.object(ml, "_hyprctl_json", side_effect=hyprctl))
        self.capture = self.stack.enter_context(
            mock.patch.object(ml, "capture_window_frame", side_effect=capture))
        self.play = self.stack.enter_context(
            mock.patch.object(ml, "play_gtk_overlay", return_value=(True, "played")))

    def set_env(self, env):
        for key in ("DEMIARCH_MAGIC_LAMP", "DEMIARCH_MAGIC_LAMP_DISABLE"):
            os.environ.pop(key, None)
        os.environ.update(env)

    def command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return ml.main(list(args))

    def run_capture(self):
        return self.command("capture", "0xa", "--rect", "100,80,900,600")

    def run_restore(self):
        frame = ml.cached_frame_path("0xa")
        os.makedirs(os.path.dirname(frame), exist_ok=True)
        with open(frame, "wb") as fh:
            fh.write(b"png")
        return self.command("animate", "restore", "0xa", "--source", "100,80,900,600",
                            "--target", "700,1040,120,36", "--workspace", "1", "--monitor", "MOCK-1")

    def saved_bytes(self):
        with open(ml.config_file_path(), "rb") as fh:
            return fh.read()

    def check(self, saved, env, enabled):
        for name in ("capture", "restore"):
            with self.subTest(command=name, saved=saved, env=env):
                ml.save_config({**ml.DEFAULT_CONFIG, "enabled": saved})
                before = self.saved_bytes()
                self.set_env(env)
                self.capture.reset_mock()
                self.play.reset_mock()
                result = self.run_capture() if name == "capture" else self.run_restore()
                action = self.capture if name == "capture" else self.play
                self.assertEqual(result, 0 if enabled else 1)
                self.assertEqual(action.call_count, 1 if enabled else 0)
                if not enabled:
                    self.assertEqual(ml.read_last_action()["reason"], "disabled")
                elif name == "restore":
                    self.assertEqual(self.play.call_args.args[1], "restore")
                self.assertEqual(self.saved_bytes(), before)

    def test_force_on_overrides_disabled_config(self):
        self.check(False, {"DEMIARCH_MAGIC_LAMP": "1"}, True)

    def test_force_off_overrides_enabled_config(self):
        self.check(True, {"DEMIARCH_MAGIC_LAMP_DISABLE": "1"}, False)
        self.check(True, {"DEMIARCH_MAGIC_LAMP": "0"}, False)

    def test_disable_env_takes_priority(self):
        for saved in (False, True):
            self.check(saved, {"DEMIARCH_MAGIC_LAMP": "1", "DEMIARCH_MAGIC_LAMP_DISABLE": "1"}, False)

    def test_without_override_saved_config_applies(self):
        for saved in (False, True):
            self.check(saved, {}, saved)
            self.check(saved, {"DEMIARCH_MAGIC_LAMP": "", "DEMIARCH_MAGIC_LAMP_DISABLE": "0"}, saved)

    def test_overrides_match_minimize_sh(self):
        values = [None, "", "1", "0", "true", "false", "yes", "no", "on", "off", "TRUE", "other"]
        script = (
            'eval "$(sed -n \'/^magic_lamp_enabled() {/,/^}/p\' "$1")"; '
            'shift; '
            'while [[ $# -ge 2 ]]; do '
            'unset DEMIARCH_MAGIC_LAMP DEMIARCH_MAGIC_LAMP_DISABLE; '
            '[[ $1 == "<unset>" ]] || export DEMIARCH_MAGIC_LAMP=$1; '
            '[[ $2 == "<unset>" ]] || export DEMIARCH_MAGIC_LAMP_DISABLE=$2; '
            'if magic_lamp_enabled; then echo 1; else echo 0; fi; '
            'shift 2; '
            'done'
        )
        for saved in (False, True):
            ml.save_config({**ml.DEFAULT_CONFIG, "enabled": saved})
            cases = [(v, d) for v in values for d in (None, "0", "1")]
            args = []
            for value, disable in cases:
                args.extend(["<unset>" if value is None else value,
                             "<unset>" if disable is None else disable])
            result = subprocess.run(["bash", "-c", script, "bash", MINIMIZE_SH_PATH, *args],
                                    env=os.environ.copy(), capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = result.stdout.split()
            self.assertEqual(len(expected), len(cases), result.stderr)
            for (value, disable), want in zip(cases, expected):
                env = {}
                if value is not None:
                    env["DEMIARCH_MAGIC_LAMP"] = value
                if disable is not None:
                    env["DEMIARCH_MAGIC_LAMP_DISABLE"] = disable
                self.set_env(env)
                self.assertEqual(bool(ml.effective_enabled(ml.load_config())), want == "1", (saved, env))

    def test_overrides_do_not_create_config(self):
        self.set_env({"DEMIARCH_MAGIC_LAMP_DISABLE": "1"})
        self.assertEqual(self.run_capture(), 1)
        self.assertEqual(self.run_restore(), 1)
        self.set_env({"DEMIARCH_MAGIC_LAMP": "1"})
        self.assertEqual(self.run_capture(), 0)
        self.assertEqual(self.run_restore(), 0)
        self.assertFalse(os.path.exists(ml.config_file_path()))

    def test_saving_settings_keeps_saved_enabled_value(self):
        for saved, env in ((False, {"DEMIARCH_MAGIC_LAMP": "1"}),
                           (True, {"DEMIARCH_MAGIC_LAMP_DISABLE": "1"})):
            with self.subTest(saved=saved, env=env):
                ml.save_config({**ml.DEFAULT_CONFIG, "enabled": saved})
                self.set_env(env)
                self.assertEqual(self.command("set", "fps", "30"), 0)
                self.assertEqual(ml.load_config()["enabled"], saved)
                self.assertEqual(ml.load_config()["fps"], 30)
                self.assertEqual(self.command("toggle"), 0)
                self.assertEqual(ml.load_config()["enabled"], not saved)
                self.assertEqual(self.command("disable" if not saved else "enable"), 0)
                self.assertEqual(ml.load_config()["enabled"], saved)



class TestDecoratedRectMath(unittest.TestCase):
    """Pure decorated-frame calculation used by minimize.sh."""

    @classmethod
    def setUpClass(cls):
        with open(MINIMIZE_SH_PATH, encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("def decorated_frame(")
        end = src.index("    def r2:", start)
        cls.program = src[start:end]

    def frame(self, rect="120,80,900,600", mon="0 0 1920 1080", border=3, bar=0, fullscreen=False):
        out = subprocess.run(
            ["jq", "-cn", "--arg", "rect", rect, "--arg", "mon", mon,
             "--argjson", "b", str(border), "--argjson", "bar", str(bar),
             "--argjson", "fs", json.dumps(fullscreen),
             self.program + " decorated_frame($rect; $mon; $b; $bar; $fs)"],
            capture_output=True, text=True, check=True).stdout.strip()
        if not out:
            return None
        data = json.loads(out)
        x, y, w, h = [round(float(v)) for v in rect.split(",")]
        left, top, right, bottom = data["pads"]
        return [x - left, y - top, w + left + right, h + top + bottom], data["clips"]

    def test_border_only(self):
        self.assertEqual(self.frame(), ([117, 77, 906, 606], [0, 0, 0, 0]))

    def test_hyprbar_plus_border(self):
        self.assertEqual(self.frame(bar=28), ([117, 49, 906, 634], [0, 0, 0, 0]))
        self.assertEqual(self.frame(border=0, bar=28), ([120, 52, 900, 628], [0, 0, 0, 0]))

    def test_fullscreen_or_no_border(self):
        self.assertEqual(self.frame(border=0), ([120, 80, 900, 600], [0, 0, 0, 0]))
        self.assertEqual(self.frame(bar=28, fullscreen=True), ([120, 80, 900, 600], [0, 0, 0, 0]))

    def test_clamped_to_monitor_edges(self):
        self.assertEqual(
            self.frame(rect="-1530,10,400,300", mon="-1536 0 1536 864", bar=28),
            ([-1533, 0, 406, 313], [0, 21, 0, 0]))
        self.assertEqual(
            self.frame(rect="-1536,0,1536,864", mon="-1536 0 1536 864", bar=28),
            ([-1536, 0, 1536, 864], [3, 31, 3, 3]))
        self.assertEqual(
            self.frame(rect="1800,780,120,300", bar=28),
            ([1797, 749, 123, 331], [0, 0, 3, 3]))

    def test_capture_validation_includes_title_bar(self):
        win = ml.Rect(100, 100, 800, 600)
        captured = ml.Rect(75, 35, 850, 690)
        self.assertFalse(ml.capture_rect_matches_window(captured, win))
        self.assertTrue(ml.capture_rect_matches_window(captured, win, title_bar_height=40))
        self.assertFalse(ml.capture_rect_matches_window(ml.Rect(75, -50, 850, 775), win,
                                                        title_bar_height=40))


class TestDecoratedCapture(TestBorderCapture):
    def setUp(self):
        super().setUp()
        path = os.path.join(self.bin_dir, "hyprctl")
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        body = body.replace("  clients)", """  hyprbars-decorations)
    if [[ -f $MOCK/decorations.json ]]; then cat "$MOCK/decorations.json"; else
      echo "unknown request"; exit 1; fi ;;
  clients)""", 1)
        self._write(path, body)
        self.env["HOME"] = self.tmp.name
        self.configure()

    def configure(self, border=3, rounding=0, bars=True):
        opts = {"general:border_size": {"int": border}, "decoration:rounding": {"int": rounding}}
        if bars:
            opts.update({
                "plugin:hyprbars:bar_height": {"int": 28},
                "plugin:hyprbars:enabled": {"bool": True},
                "plugin:hyprbars:bar_padding": {"int": 10},
                "plugin:hyprbars:bar_part_of_window": {"bool": True},
                "plugin:hyprbars:bar_precedence_over_border": {"bool": True},
            })
        self.options(opts)

    def expect(self, rect, pads=None):
        cap, mn, rs = self.cycle()
        self.assertIn("--rect " + rect, cap)
        for line in (mn, rs):
            self.assertIn("--source " + rect, line)
            if pads is not None:
                self.assertIn("--border-pads " + pads, line)
        return cap

    def reset_log(self):
        open(os.path.join(self.mock, "lamp.log"), "w").close()

    def test_plugin_reports_full_decorated_window(self):
        self.write_json("decorations.json", {"border": 5, "bar_height": 28, "bar_precedence": True})
        cap = self.expect("115,47,910,638", "5,5,5,5")
        self.assertIn("--title-bar-height 28", cap)

    def test_plugin_reports_client_side_decorations_and_no_border(self):
        self.write_json("decorations.json", {"border": 3, "bar_height": 0, "bar_precedence": True})
        cap = self.expect("117,77,906,606", "3,3,3,3")
        self.assertNotIn("--title-bar-height", cap)
        self.reset_log()
        self.write_json("decorations.json", {"border": 0, "bar_height": 28, "bar_precedence": True})
        self.expect("120,52,900,628")

    def test_title_bar_without_plugin_report(self):
        self.expect("117,49,906,634", "3,3,3,3")

    def test_bar_outside_the_border(self):
        self.write_json("decorations.json", {"border": 3, "bar_height": 28, "bar_precedence": False})
        self.expect("117,49,906,634", "3,0,3,3")

    def test_fallback_respects_windows_without_bars(self):
        for fields in ({"tags": ["game*"]}, {"tags": [], "title": "Picture-in-Picture"}):
            self.reset_log()
            self.client(**fields)
            self.expect("117,77,906,606")
        self.reset_log()
        self.client(tags=[], title="Panel", **{"class": "org.demiarch.panel"})
        self.expect("120,80,900,600")

    def test_fallback_respects_disabled_title_bars(self):
        cfg = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch")
        os.makedirs(cfg, exist_ok=True)
        with open(os.path.join(cfg, "hyprbars"), "w", encoding="utf-8") as fh:
            fh.write("never\n")
        self.expect("117,77,906,606")

    def test_fractional_scale_clamps_title_bar_and_border(self):
        # 2400x1350 at 1.25 is 1920x1080 logical pixels; the second monitor starts at x=-1920.
        self.write_json("monitors.json", [{"id": 0, "x": -1920, "y": 0, "width": 2400, "height": 1350,
                                           "scale": 1.25, "transform": 0}])
        self.client(at=[-1918, 20], size=[900, 600])
        self.write_json("decorations.json", {"border": 3, "bar_height": 28, "bar_precedence": True})
        _, mn, _ = self.cycle()
        lamp = self.log("lamp.log")
        cap = next(e for e in lamp if e.startswith("capture"))
        self.assertIn("--rect -1920,0,905,623", cap)
        self.assertIn("--source -1920,0,905,623", mn)
        self.assertIn("--border-pads 2,0,3,3", mn)

    def test_fullscreen_window_uses_plain_rect(self):
        self.client(fullscreen=2)
        self.write_json("decorations.json", {"border": 0, "bar_height": 0, "bar_precedence": True})
        # The restore of a fullscreen window is exercised separately; check the minimize capture.
        r = self.run_min("minimize", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.wait_for(lambda: any(e.startswith("animate minimize") for e in self.log("lamp.log")))
        lamp = self.log("lamp.log")
        self.assertIn("--rect 120,80,900,600", next(e for e in lamp if e.startswith("capture")))
        self.assertIn("--source 120,80,900,600", next(e for e in lamp if e.startswith("animate minimize")))


for _name in [n for n in dir(TestBorderCapture) if n.startswith("test_")]:
    setattr(TestDecoratedCapture, _name, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
