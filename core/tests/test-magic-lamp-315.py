#!/usr/bin/env python3
"""Tests for re-enabling the magic-lamp minimize/restore animation (#315).

Covers top/bottom bar target math with multi-monitor offsets and clamping, overlay
monitor selection, clean fallbacks, watchdog timing, no_anim restore, ordering, and
the opt-out switches.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HYPR = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr")
MAGIC_LAMP_PATH = os.path.join(HYPR, "magic-lamp.py")
MINIMIZE_SH_PATH = os.path.join(HYPR, "minimize.sh")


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
        self.assertLess(ml.overlay_watchdog_seconds({"duration_ms": 1200}) + 1.0, 5.0)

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
    echo "$d" >> "$MOCK/log"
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
        off = next(i for i, e in enumerate(hypr) if 'prop = "no_anim", value = "0"' in e)
        self.assertLess(on, tag)
        self.assertLess(tag, off)

        r = self.run_min("restore", "0xa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("demiarch-minimized", self.tags())
        hypr = self.log("log")
        rest = next(i for i, e in enumerate(self.log("lamp.log")) if e.startswith("animate restore 0xa"))
        self.assertGreaterEqual(rest, 0)
        untag = max(i for i, e in enumerate(hypr) if "-demiarch-minimized" in e)
        ons = [i for i, e in enumerate(hypr) if 'prop = "no_anim", value = "1"' in e]
        offs = [i for i, e in enumerate(hypr) if 'prop = "no_anim", value = "0"' in e]
        self.assertEqual(len(ons), 2)
        self.assertEqual(len(offs), 2)
        self.assertLess(ons[1], untag)
        self.assertLess(untag, offs[1])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
