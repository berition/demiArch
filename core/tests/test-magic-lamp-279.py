#!/usr/bin/env python3
"""Automated test suite for magic-lamp minimize/restore animation (#279)."""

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
MAGIC_LAMP_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "magic-lamp.py")
MINIMIZE_SH_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "minimize.sh")
RULES_LUA_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "rules.lua")
FLOATING_PROFILE = os.path.join(REPO_ROOT, "core", "desktops", "floating", "profile.conf")
TILING_PROFILE = os.path.join(REPO_ROOT, "core", "desktops", "tiling", "profile.conf")
DOCS_PATH = os.path.join(REPO_ROOT, "docs", "magic-lamp.md")
DOCS_README = os.path.join(REPO_ROOT, "docs", "README.md")
BAR_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "demiarch-bar.py")


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


ml = load_magic_lamp()


def load_bar():
    loader = importlib.machinery.SourceFileLoader("demiarch_bar", BAR_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


bar = load_bar()


class TestFunnelMath(unittest.TestCase):
    def setUp(self):
        self.src = ml.Rect(200, 120, 800, 500)
        self.bounds = ml.Rect(0, 0, 1920, 1080)
        self.bottom_pill = ml.Rect(900, 1040, 120, 36)
        self.top_pill = ml.Rect(900, 4, 120, 36)
        self.left_pill = ml.Rect(4, 500, 36, 120)
        self.right_pill = ml.Rect(1880, 500, 36, 120)

    def test_all_curves_bounds_and_monotonicity(self):
        for curve in ml.VALID_CURVES:
            self.assertAlmostEqual(ml.ease(0.0, curve), 0.0, places=6)
            self.assertAlmostEqual(ml.ease(1.0, curve), 1.0, places=6)
            prev = -1.0
            for step in range(21):
                val = ml.ease(step / 20.0, curve)
                self.assertGreaterEqual(val, prev - 1e-9, msg=f"{curve} non-monotonic")
                self.assertGreaterEqual(val, 0.0)
                self.assertLessEqual(val, 1.0)
                prev = val

    def test_minimize_endpoints_bottom_edge(self):
        f0 = ml.compute_funnel_frame(
            self.src, self.bottom_pill, 0.0, direction="minimize", slices=20, edge="bottom"
        )
        self.assertEqual(f0["edge"], "bottom")
        self.assertAlmostEqual(f0["alpha"], 1.0)
        self.assertAlmostEqual(f0["slices"][0]["dst"][0], self.src.x, places=3)
        self.assertAlmostEqual(f0["slices"][0]["dst"][1], self.src.y, places=3)
        self.assertAlmostEqual(f0["slices"][0]["dst"][2], self.src.w, places=3)
        last = f0["slices"][-1]["dst"]
        self.assertAlmostEqual(last[1] + last[3], self.src.bottom, places=3)

        f1 = ml.compute_funnel_frame(
            self.src, self.bottom_pill, 1.0, direction="minimize", slices=20, edge="bottom"
        )
        self.assertAlmostEqual(f1["alpha"], 0.0)
        self.assertAlmostEqual(f1["slices"][0]["dst"][0], self.bottom_pill.x, places=3)
        self.assertAlmostEqual(f1["slices"][0]["dst"][1], self.bottom_pill.y, places=3)
        self.assertAlmostEqual(f1["slices"][0]["dst"][2], self.bottom_pill.w, places=3)
        last1 = f1["slices"][-1]["dst"]
        self.assertAlmostEqual(last1[1] + last1[3], self.bottom_pill.bottom, places=3)

    def test_funnel_pinches_near_pill_narrower_than_far_edge(self):
        mid = ml.compute_funnel_frame(
            self.src,
            self.bottom_pill,
            0.45,
            direction="minimize",
            slices=24,
            style="funnel",
            edge="bottom",
        )
        far_w = mid["slices"][0]["dst"][2]
        near_w = mid["slices"][-1]["dst"][2]
        self.assertLess(near_w, far_w)
        self.assertGreater(near_w, self.bottom_pill.w - 1.0)
        self.assertLess(far_w, self.src.w + 1.0)

    def test_restore_is_reverse_of_minimize(self):
        f_start = ml.compute_funnel_frame(
            self.src, self.bottom_pill, 0.0, direction="restore", slices=16, edge="bottom"
        )
        f_end = ml.compute_funnel_frame(
            self.src, self.bottom_pill, 1.0, direction="restore", slices=16, edge="bottom"
        )
        self.assertAlmostEqual(f_start["effective_progress"], 1.0, places=6)
        self.assertAlmostEqual(f_end["effective_progress"], 0.0, places=6)
        self.assertAlmostEqual(f_start["slices"][0]["dst"][2], self.bottom_pill.w, places=3)
        self.assertAlmostEqual(f_end["slices"][0]["dst"][2], self.src.w, places=3)

    def test_all_four_edges_and_auto_inference(self):
        cases = [
            ("bottom", self.bottom_pill),
            ("top", self.top_pill),
            ("left", self.left_pill),
            ("right", self.right_pill),
        ]
        for expected_edge, pill in cases:
            inferred = ml.infer_edge(self.src, pill, self.bounds)
            self.assertEqual(inferred, expected_edge)
            mid = ml.compute_funnel_frame(
                self.src, pill, 0.5, direction="minimize", slices=16, edge="auto", bounds=self.bounds
            )
            self.assertEqual(mid["edge"], expected_edge)
            self.assertEqual(len(mid["slices"]), 16)
            for sl in mid["slices"]:
                dx, dy, dw, dh = sl["dst"]
                self.assertGreaterEqual(dx, self.bounds.x - 1e-6)
                self.assertGreaterEqual(dy, self.bounds.y - 1e-6)
                self.assertLessEqual(dx + dw, self.bounds.right + 1e-6)
                self.assertLessEqual(dy + dh, self.bounds.bottom + 1e-6)
                self.assertGreaterEqual(dw, 0.0)
                self.assertGreaterEqual(dh, 0.0)

    def test_bounds_clamping_with_offscreen_window(self):
        offscreen = ml.Rect(-300, -100, 900, 700)
        frame = ml.compute_funnel_frame(
            offscreen, self.bottom_pill, 0.2, direction="minimize", slices=16, bounds=self.bounds
        )
        for sl in frame["slices"]:
            dx, dy, dw, dh = sl["dst"]
            self.assertGreaterEqual(dx, self.bounds.x)
            self.assertGreaterEqual(dy, self.bounds.y)
            self.assertLessEqual(dx + dw, self.bounds.right)
            self.assertLessEqual(dy + dh, self.bounds.bottom)

    def test_all_styles_differ_mid_animation(self):
        widths = {}
        for style in ml.VALID_STYLES:
            f = ml.compute_funnel_frame(
                self.src, self.bottom_pill, 0.4, slices=20, style=style, edge="bottom"
            )
            widths[style] = round(f["slices"][5]["dst"][2], 4)
        self.assertEqual(len(set(widths.values())), len(ml.VALID_STYLES))


    def test_default_slices_is_48(self):
        self.assertEqual(ml.DEFAULT_CONFIG["slices"], 48)
        frame = ml.compute_funnel_frame(self.src, self.bottom_pill, 0.5, edge="bottom")
        self.assertEqual(len(frame["slices"]), 48)

    def test_two_phase_pinch_then_pour(self):
        self.assertEqual(ml.funnel_phases(0.0), (0.0, 0.0))
        self.assertEqual(ml.funnel_phases(1.0), (1.0, 1.0))
        pinch, pour = ml.funnel_phases(ml.POUR_START)
        self.assertGreater(pinch, 0.0)
        self.assertEqual(pour, 0.0)
        pinch, pour = ml.funnel_phases(ml.PINCH_END)
        self.assertAlmostEqual(pinch, 1.0)
        self.assertLess(pour, 0.5)
        # Each phase applies the configured curve exactly once.
        for curve in ml.VALID_CURVES:
            t = 0.2
            pinch, pour = ml.funnel_phases(t, curve)
            self.assertAlmostEqual(pinch, ml.ease(t / ml.PINCH_END, curve))
            self.assertAlmostEqual(pour, ml.ease((t - ml.POUR_START) / (1.0 - ml.POUR_START), curve))
            prev = (0.0, 0.0)
            for step in range(101):
                cur = ml.funnel_phases(step / 100.0, curve)
                self.assertGreaterEqual(cur[0], prev[0] - 1e-9)
                self.assertGreaterEqual(cur[1], prev[1] - 1e-9)
                prev = cur

    @staticmethod
    def _bbox(frame):
        d = [s["dst"] for s in frame["slices"]]
        x0 = min(v[0] for v in d)
        y0 = min(v[1] for v in d)
        x1 = max(v[0] + v[2] for v in d)
        y1 = max(v[1] + v[3] for v in d)
        return (x0, y0, x1 - x0, y1 - y0)

    def _assert_rect(self, got, want):
        for g, w in zip(got, (want.x, want.y, want.w, want.h)):
            self.assertAlmostEqual(g, w, places=6)

    def test_geometry_all_edges_and_directions(self):
        import math

        cases = (("bottom", self.bottom_pill), ("top", self.top_pill),
                 ("left", self.left_pill), ("right", self.right_pill))
        for edge, pill in cases:
            axis = 1 if edge in ("top", "bottom") else 0
            for direction in ("minimize", "restore"):
                for t in (0.0, 0.25, 0.5, 0.75, 1.0):
                    frame = ml.compute_funnel_frame(self.src, pill, t, direction=direction, edge=edge)
                    prev = None
                    for sl in frame["slices"]:
                        dst = sl["dst"]
                        self.assertTrue(all(math.isfinite(v) for v in dst + tuple(sl["src"])))
                        self.assertGreaterEqual(dst[2], 0.0)
                        self.assertGreaterEqual(dst[3], 0.0)
                        if prev is not None:
                            # Strips stay in order and contiguous, never inverted.
                            self.assertAlmostEqual(prev[axis] + prev[axis + 2], dst[axis], places=6)
                        prev = dst
                    timeline = t if direction == "minimize" else 1.0 - t
                    if timeline == 0.0:
                        self._assert_rect(self._bbox(frame), self.src)
                    elif timeline == 1.0:
                        self._assert_rect(self._bbox(frame), pill)

    def test_dock_edge_stays_anchored_after_pinch(self):
        cases = (("bottom", self.bottom_pill), ("top", self.top_pill),
                 ("left", self.left_pill), ("right", self.right_pill))
        for edge, pill in cases:
            for step in range(int(ml.PINCH_END * 100) + 1, 101):
                x, y, w, h = self._bbox(ml.compute_funnel_frame(self.src, pill, step / 100.0, edge=edge))
                near = {"bottom": (y + h, pill.bottom), "top": (y, pill.y),
                        "left": (x, pill.x), "right": (x + w, pill.right)}[edge]
                self.assertAlmostEqual(near[0], near[1], places=6, msg=f"{edge} {step}")

    def test_restore_mirrors_minimize_geometry(self):
        for t in (0.1, 0.3, 0.6, 0.9):
            a = ml.compute_funnel_frame(self.src, self.bottom_pill, t, direction="minimize", edge="bottom")
            b = ml.compute_funnel_frame(self.src, self.bottom_pill, 1.0 - t, direction="restore", edge="bottom")
            for sa, sb in zip(a["slices"], b["slices"]):
                for va, vb in zip(sa["dst"], sb["dst"]):
                    self.assertAlmostEqual(va, vb, places=6)
            self.assertAlmostEqual(a["alpha"], b["alpha"], places=3)

    def test_overlapping_target_still_collapses(self):
        pill = ml.Rect(300, 50, 100, 40)
        frame = ml.compute_funnel_frame(self.src, pill, 1.0, edge="bottom")
        self._assert_rect(self._bbox(frame), pill)


class TestCornerMask(unittest.TestCase):
    def test_borders_default_on(self):
        self.assertTrue(ml.DEFAULT_CONFIG["borders"])
        self.assertEqual(ml.CONFIG_SCHEMA["borders"][0], "bool")

    def test_outline_cuts_corners(self):
        pts = ml.corner_mask_outline(200, 100, 20)
        self.assertTrue(all(-1e-9 <= x <= 200 + 1e-9 and -1e-9 <= y <= 100 + 1e-9 for x, y in pts))
        self.assertNotIn((0.0, 0.0), pts)
        # The diagonal point of a circular corner lies on the circle.
        diag = min(pts, key=lambda p: abs((200 - p[0]) - p[1]) + (0 if p[0] > 100 and p[1] < 50 else 1e9))
        self.assertAlmostEqual(200 - diag[0], 20 - 20 / 2 ** 0.5, delta=0.5)

    def test_superellipse_power_fills_corner_more(self):
        def diag(power):
            pts = ml.corner_mask_outline(200, 200, 40, power)
            return min(abs(p[0]) + abs(p[1]) for p in pts)
        self.assertLess(diag(10.0), diag(2.0))

    def test_clipped_side_is_not_rounded_at_the_cut(self):
        pts = ml.corner_mask_outline(200, 100, 20, 2.0, (30, 0, 0, 0))
        self.assertAlmostEqual(min(p[0] for p in pts), -30.0)

    def test_square_outline_without_radius(self):
        self.assertEqual(len(ml.corner_mask_outline(10, 10, 0)), 4)

    def test_mask_is_baked_into_argb_surface(self):
        import types

        calls = []

        class Surface:
            def __init__(self, fmt=None, w=400, h=200):
                self.fmt, self.w, self.h = fmt, w, h
            def get_width(self):
                return self.w
            def get_height(self):
                return self.h
            def flush(self):
                calls.append("flush")

        class Ctx:
            def __init__(self, s):
                self.pts = []
            def move_to(self, x, y):
                self.pts.append((x, y))
            def line_to(self, x, y):
                self.pts.append((x, y))
            def close_path(self):
                calls.append(("path", list(self.pts)))
            def set_source_surface(self, s, x, y):
                calls.append(("source", s))
            def fill(self):
                calls.append("fill")

        fake = types.SimpleNamespace(ImageSurface=Surface, Context=Ctx, FORMAT_ARGB32="argb")
        src = Surface()
        self.assertIs(ml.mask_rounded_surface(fake, src, 0), src)
        out = ml.mask_rounded_surface(fake, src, 10, 2.0, (0, 0, 0, 0), (2.0, 2.0))
        self.assertEqual((out.fmt, out.w, out.h), ("argb", 400, 200))
        path = calls[0][1]
        # The radius is scaled from logical to surface pixels.
        self.assertAlmostEqual(path[0][0], 380.0)
        self.assertEqual(calls[1], ("source", src))
        self.assertEqual(calls[2:], ["fill", "flush"])

    def test_resolve_corner_mask(self):
        parser = ml.build_parser()
        cfg = dict(ml.DEFAULT_CONFIG)
        args = parser.parse_args(["animate", "minimize", "0xa"])
        self.assertIsNone(ml.resolve_corner_mask(cfg, args))
        args = parser.parse_args(["animate", "minimize", "0xa", "--outer-rounding", "38",
                                  "--rounding-power", "10", "--corner-clip", "4,0,0,2"])
        mask = ml.resolve_corner_mask(cfg, args)
        self.assertEqual(mask["outer_rounding"], 38.0)
        self.assertEqual(mask["rounding_power"], 10.0)
        self.assertEqual(mask["clip"], (4.0, 0.0, 0.0, 2.0))
        cfg["borders"] = False
        self.assertIsNone(ml.resolve_corner_mask(cfg, args))
        with self.assertRaises(ValueError):
            ml.parse_insets("1,2,3")
        with self.assertRaises(ValueError):
            ml.parse_insets("-1,0,0,0")

    def test_overlay_applies_corner_mask(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("def _play_gtk_overlay("):src.index("def on_draw(")]
        self.assertIn("surface = mask_rounded_surface(", body)
        self.assertIn("corner_mask=corner_mask", src[src.index("def cmd_animate("):])


class TestGeometryAndCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = os.environ.copy()
        self.env["XDG_CONFIG_HOME"] = os.path.join(self.tmp.name, "config")
        self.env["XDG_RUNTIME_DIR"] = os.path.join(self.tmp.name, "run")
        self.env["XDG_STATE_HOME"] = os.path.join(self.tmp.name, "state")
        self.env.pop("WAYLAND_DISPLAY", None)
        self.geom_path = os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch-bar", "geometry.json")
        os.makedirs(os.path.dirname(self.geom_path), exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _run_cli(self, *args):
        return subprocess.run(
            [sys.executable, MAGIC_LAMP_PATH, *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _write_geometry(self, payload):
        with open(self.geom_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)

    def test_pill_geometry_lookup_and_fallbacks(self):
        self._write_geometry(
            {
                "updated_at": time.time(),
                "windows": {
                    "0xabc1": {"x": 800, "y": 1040, "w": 140, "h": 36, "monitor": "DP-1", "workspace": 1}
                },
                "workspaces": {
                    "1": {"x": 760, "y": 1040, "w": 40, "h": 36, "monitor": "DP-1"},
                    "2": {"x": 960, "y": 1040, "w": 40, "h": 36, "monitor": "DP-1"},
                },
            }
        )
        rect, mon, kind = ml.lookup_pill_geometry("0xABC1", workspace=1, geometry_path=self.geom_path)
        self.assertEqual(kind, "window")
        self.assertEqual(mon, "DP-1")
        self.assertEqual((rect.x, rect.y, rect.w, rect.h), (800, 1040, 140, 36))

        rect2, mon2, kind2 = ml.lookup_pill_geometry("0xdead", workspace=2, geometry_path=self.geom_path)
        self.assertEqual(kind2, "workspace")
        self.assertEqual((rect2.x, rect2.y, rect2.w, rect2.h), (960, 1040, 40, 36))

        self._write_geometry({"updated_at": time.time() - 200000, "windows": {"0xabc1": {"x": 1, "y": 1, "w": 10, "h": 10}}})
        self.assertEqual(ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path), (None, None, None))

        os.unlink(self.geom_path)
        self.assertEqual(ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path), (None, None, None))


    def test_geometry_path_matches_demiarch_bar(self):
        old = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR",)}
        try:
            os.environ["XDG_RUNTIME_DIR"] = self.env["XDG_RUNTIME_DIR"]
            self.assertEqual(ml.bar_geometry_file_path(), bar.geometry_file_path())
            self.assertEqual(
                ml.bar_geometry_file_path(),
                os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch-bar", "geometry.json"),
            )
            os.environ.pop("XDG_RUNTIME_DIR", None)
            self.assertEqual(ml.bar_geometry_file_path(), bar.geometry_file_path())
            self.assertEqual(ml.bar_geometry_file_path(), "/tmp/demiarch-bar/geometry.json")
        finally:
            if old["XDG_RUNTIME_DIR"] is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old["XDG_RUNTIME_DIR"]

    def test_width_height_fields_preferred_over_w_h(self):
        self._write_geometry(
            {
                "updated_at": time.time(),
                "windows": {
                    "0xabc1": {
                        "x": 10, "y": 20, "width": 140, "height": 36,
                        "w": 1, "h": 1, "monitor": "DP-1",
                    }
                },
            }
        )
        rect, _, kind = ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path)
        self.assertEqual(kind, "window")
        self.assertEqual((rect.w, rect.h), (140, 36))

    def test_iso8601_updated_at_staleness(self):
        import datetime

        fresh = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        stale = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=3)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        entry = {"x": 5, "y": 6, "width": 100, "height": 30}
        self._write_geometry({"updated_at": fresh, "windows": {"0xabc1": entry}})
        rect, _, kind = ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path)
        self.assertEqual(kind, "window")
        self.assertEqual((rect.w, rect.h), (100, 30))

        self._write_geometry({"updated_at": stale, "windows": {"0xabc1": entry}})
        self.assertEqual(ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path), (None, None, None))

        stale_offset = (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=3)
        ).isoformat()
        self._write_geometry({"updated_at": stale_offset, "windows": {"0xabc1": entry}})
        self.assertEqual(ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path), (None, None, None))

        naive_stale = (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=3)
        ).replace(tzinfo=None).isoformat()
        self._write_geometry({"updated_at": naive_stale, "windows": {"0xabc1": entry}})
        self.assertEqual(ml.lookup_pill_geometry("0xabc1", geometry_path=self.geom_path), (None, None, None))

    def test_bar_registry_geometry_contract(self):
        """Write geometry.json through demiarch-bar's TaskbarGeometryRegistry and read it back."""
        old_rt = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.env["XDG_RUNTIME_DIR"]
        try:
            reg = bar.TaskbarGeometryRegistry()
            reg.set_window_rect("0xabc1", 800, 1040, 140, 36, monitor="DP-1", workspace=1)
            reg.set_workspace_rect(2, 960, 1040, 40, 36, monitor="DP-1")
            reg.save()
            written = bar.geometry_file_path()
            self.assertEqual(written, ml.bar_geometry_file_path())
            with open(written, encoding="utf-8") as fh:
                payload = json.load(fh)
            self.assertIsInstance(payload["updated_at"], str)
            self.assertIn("width", payload["windows"]["0xabc1"])

            rect, mon, kind = ml.lookup_pill_geometry("0xabc1", workspace=1)
            self.assertEqual(kind, "window")
            self.assertEqual(mon, "DP-1")
            self.assertEqual((rect.x, rect.y, rect.w, rect.h), (800, 1040, 140, 36))

            rect2, _, kind2 = ml.lookup_pill_geometry("0xdead", workspace=2)
            self.assertEqual(kind2, "workspace")
            self.assertEqual((rect2.x, rect2.y, rect2.w, rect2.h), (960, 1040, 40, 36))

            import datetime

            payload["updated_at"] = (
                datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=3)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            with open(written, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            self.assertEqual(ml.lookup_pill_geometry("0xabc1", workspace=1), (None, None, None))
        finally:
            if old_rt is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_rt

    def test_cli_status_config_toggle_set_and_last(self):
        r = self._run_cli("status", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        # Enabled by default again after v0.1.24 (#315).
        self.assertTrue(ml.DEFAULT_CONFIG["enabled"])
        self.assertTrue(st["enabled"])
        self.assertEqual(st["duration_ms"], 1000)
        self.assertFalse(st["geometry_available"])

        r_plain = self._run_cli("status")
        self.assertEqual(r_plain.returncode, 0)
        self.assertIn("magic-lamp: enabled", r_plain.stdout)

        self.assertEqual(self._run_cli("enable").returncode, 0)
        self.assertTrue(json.loads(self._run_cli("config", "--json").stdout)["enabled"])
        self.assertEqual(self._run_cli("toggle").returncode, 0)
        self.assertFalse(json.loads(self._run_cli("config", "--json").stdout)["enabled"])
        self.assertEqual(self._run_cli("disable").returncode, 0)
        self.assertFalse(json.loads(self._run_cli("config", "--json").stdout)["enabled"])

        self.assertEqual(self._run_cli("set", "duration_ms", "180").returncode, 0)
        self.assertEqual(self._run_cli("set", "style", "suction").returncode, 0)
        self.assertEqual(self._run_cli("set", "curve", "ease_out_quint").returncode, 0)
        cfg = json.loads(self._run_cli("config", "--json").stdout)
        self.assertEqual(cfg["duration_ms"], 180)
        self.assertEqual(cfg["style"], "suction")
        self.assertEqual(cfg["curve"], "ease_out_quint")

        self.assertNotEqual(self._run_cli("set", "duration_ms", "10").returncode, 0)
        self.assertNotEqual(self._run_cli("set", "bogus_key", "1").returncode, 0)

        last = json.loads(self._run_cli("last", "--json").stdout)
        self.assertEqual(last["action"], "set")
        self.assertEqual(last["status"], "error")

        self.assertEqual(self._run_cli("reset").returncode, 0)
        reset_cfg = json.loads(self._run_cli("config", "--json").stdout)
        self.assertEqual(reset_cfg["duration_ms"], 1000)
        self.assertTrue(reset_cfg["enabled"])

    def test_cli_animate_dry_run_with_geometry_and_fallback(self):
        self._write_geometry(
            {
                "updated_at": time.time(),
                "windows": {
                    "0x1234": {"x": 850, "y": 1040, "w": 110, "h": 36, "monitor": "DP-1", "workspace": 1}
                },
                "workspaces": {},
            }
        )
        # Enabled by default again after v0.1.24 (#315): a dry run plans the animation.
        r_default = self._run_cli(
            "animate", "minimize", "0x1234",
            "--source", "100,100,800,600",
            "--dry-run", "--json",
        )
        self.assertEqual(r_default.returncode, 0, r_default.stderr)
        self.assertTrue(json.loads(r_default.stdout)["ok"])

        r = self._run_cli(
            "animate", "minimize", "0x1234",
            "--source", "100,100,800,600",
            "--dry-run", "--json",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["pill_source"], "window")
        self.assertEqual(data["edge"], "bottom")
        self.assertIn("0.50", data["samples"])

        r_fb = self._run_cli(
            "animate", "restore", "0x9999",
            "--source", "100,100,800,600",
            "--dry-run", "--json",
        )
        self.assertEqual(r_fb.returncode, 0)
        fb = json.loads(r_fb.stdout)
        self.assertFalse(fb["ok"])
        self.assertEqual(fb["reason"], "pill_geometry_unavailable")

        self._run_cli("disable")
        r_dis = self._run_cli(
            "animate", "minimize", "0x1234",
            "--source", "100,100,800,600",
            "--dry-run", "--json",
        )
        self.assertEqual(r_dis.returncode, 0)
        self.assertEqual(json.loads(r_dis.stdout)["reason"], "disabled")

    def test_active_animation_cancel_and_cleanup(self):
        old_rt = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.env["XDG_RUNTIME_DIR"]
        try:
            lamp_copy = os.path.join(self.tmp.name, "magic-lamp.py")
            with open(lamp_copy, "w", encoding="utf-8") as fh:
                fh.write("import time\ntime.sleep(30)\n")
            sleeper = subprocess.Popen([sys.executable, lamp_copy])
            try:
                ml.register_active_animation("0xbeef", pid=sleeper.pid)
                self.assertEqual(ml.count_active_animations(), 1)
                cancelled = ml.cancel_active_animation("0xbeef")
                self.assertTrue(cancelled)
                sleeper.wait(timeout=3)
                self.assertEqual(ml.count_active_animations(), 0)
            finally:
                if sleeper.poll() is None:
                    sleeper.kill()
                    sleeper.wait()
        finally:
            if old_rt is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_rt



    def test_cancel_does_not_signal_unrelated_reused_pid(self):
        old_rt = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.env["XDG_RUNTIME_DIR"]
        try:
            unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            lamp_copy = os.path.join(self.tmp.name, "magic-lamp.py")
            with open(lamp_copy, "w", encoding="utf-8") as fh:
                fh.write("import time\ntime.sleep(30)\n")
            matching = subprocess.Popen([sys.executable, lamp_copy])
            try:
                time.sleep(0.2)
                self.assertFalse(ml._pid_is_magic_lamp(unrelated.pid))
                self.assertTrue(ml._pid_is_magic_lamp(matching.pid))
                self.assertFalse(ml._pid_is_magic_lamp(99999999))

                ml.register_active_animation("0xaaa1", pid=unrelated.pid)
                self.assertFalse(ml.cancel_active_animation("0xaaa1"))
                time.sleep(0.2)
                self.assertIsNone(unrelated.poll(), "unrelated process must not be signaled")

                ml.register_active_animation("0xaaa2", pid=matching.pid)
                self.assertTrue(ml.cancel_active_animation("0xaaa2"))
                matching.wait(timeout=3)
                self.assertIsNotNone(matching.poll())
            finally:
                for proc in (unrelated, matching):
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
        finally:
            if old_rt is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_rt


class TestMinimizeShIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin_dir = os.path.join(self.tmp.name, "bin")
        self.mock_dir = os.path.join(self.tmp.name, "mock")
        os.makedirs(self.bin_dir, exist_ok=True)
        os.makedirs(self.mock_dir, exist_ok=True)
        self.event_log = os.path.join(self.mock_dir, "events.log")

        hyprctl = os.path.join(self.bin_dir, "hyprctl")
        with open(hyprctl, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "set -u\n"
                "if [[ ${1:-} == -j ]]; then shift; fi\n"
                "case ${1:-} in\n"
                "  clients) cat \"$MOCK/clients.json\" ;;\n"
                "  activewindow)\n"
                "    a=$(cat \"$MOCK/active\" 2>/dev/null || true)\n"
                "    if [[ -n $a ]]; then jq --arg a \"$a\" '[.[] | select(.address == $a)][0] // {}' \"$MOCK/clients.json\"\n"
                "    else echo '{}'; fi ;;\n"
                "  activeworkspace) echo '{\"name\":\"1\",\"id\":1}' ;;\n"
                "  dispatch)\n"
                "    shift; d=$*\n"
                "    echo \"HYPR:$d\" >> \"$EVENT_LOG\"\n"
                "    python3 - \"$MOCK\" \"$d\" <<'PY'\n"
                "import json, re, sys\n"
                "m, d = sys.argv[1], sys.argv[2]\n"
                "path = m + \"/clients.json\"\n"
                "cl = json.load(open(path))\n"
                "def find(a): return next((c for c in cl if c[\"address\"] == a), None)\n"
                "t = re.search(r'window\\.tag\\(\\{ window = \"address:(0x[0-9a-fA-F]+)\", tag = \"([-+])([^\"]+)\"', d)\n"
                "if t:\n"
                "    c = find(t.group(1))\n"
                "    if c is not None:\n"
                "        tags = c.setdefault(\"tags\", [])\n"
                "        if t.group(2) == \"+\" and t.group(3) not in tags: tags.append(t.group(3))\n"
                "        elif t.group(2) == \"-\" and t.group(3) in tags: tags.remove(t.group(3))\n"
                "json.dump(cl, open(path, \"w\"))\n"
                "PY\n"
                "    ;;\n"
                "esac\n"
            )
        os.chmod(hyprctl, 0o755)

        self.stub_lamp = os.path.join(self.bin_dir, "stub-magic-lamp")
        with open(self.stub_lamp, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "echo \"LAMP:$*\" >> \"$EVENT_LOG\"\n"
                "exit \"${STUB_LAMP_EXIT:-0}\"\n"
            )
        os.chmod(self.stub_lamp, 0o755)

        with open(os.path.join(self.mock_dir, "clients.json"), "w", encoding="utf-8") as fh:
            json.dump(
                [
                    {
                        "address": "0xa",
                        "workspace": {"id": 1, "name": "1"},
                        "tags": [],
                        "at": [120, 80],
                        "size": [900, 600],
                        "floating": True,
                        "fullscreen": 0,
                        "focusHistoryID": 0,
                    }
                ],
                fh,
            )
        with open(os.path.join(self.mock_dir, "active"), "w", encoding="utf-8") as fh:
            fh.write("0xa")

        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin_dir}:{self.env.get('PATH', '')}"
        self.env["MOCK"] = self.mock_dir
        self.env["EVENT_LOG"] = self.event_log
        self.env["XDG_RUNTIME_DIR"] = os.path.join(self.tmp.name, "run")
        self.env["XDG_CONFIG_HOME"] = os.path.join(self.tmp.name, "config")
        self.env.pop("DEMIARCH_MAGIC_LAMP", None)
        self.env.pop("DEMIARCH_MAGIC_LAMP_DISABLE", None)
        self.env["DEMIARCH_MAGIC_LAMP_BIN"] = self.stub_lamp
        # These hook tests exercise the opted-in animation path.
        self.env["DEMIARCH_MAGIC_LAMP"] = "1"

    def _config_path(self):
        return os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "magic-lamp.json")

    def _write_config(self, payload):
        os.makedirs(os.path.dirname(self._config_path()), exist_ok=True)
        with open(self._config_path(), "w", encoding="utf-8") as fh:
            if isinstance(payload, str):
                fh.write(payload)
            else:
                json.dump(payload, fh)

    def _tags(self, address="0xa"):
        with open(os.path.join(self.mock_dir, "clients.json"), encoding="utf-8") as fh:
            cl = json.load(fh)
        return next(c for c in cl if c["address"] == address).get("tags", [])

    def _lamp_events(self):
        time.sleep(0.3)
        return [e for e in self._read_events() if e.startswith("LAMP:")]

    def _minimize_and_restore(self):
        r1 = subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        self.assertEqual(r1.returncode, 0)
        self.assertIn("demiarch-minimized", self._tags())
        r2 = subprocess.run([MINIMIZE_SH_PATH, "restore", "0xa"], env=self.env, check=False)
        self.assertEqual(r2.returncode, 0)
        self.assertNotIn("demiarch-minimized", self._tags())

    def test_default_minimize_and_restore_spawn_magic_lamp(self):
        self.env.pop("DEMIARCH_MAGIC_LAMP", None)
        self._minimize_and_restore()
        ev = self._lamp_events()
        self.assertTrue(any(e.startswith("LAMP:capture 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate minimize 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate restore 0xa") for e in ev), ev)

    def test_config_enabled_false_does_not_spawn_magic_lamp(self):
        self.env.pop("DEMIARCH_MAGIC_LAMP", None)
        self._write_config({"enabled": False, "duration_ms": 260})
        self._minimize_and_restore()
        self.assertEqual(self._lamp_events(), [])

    def test_config_without_enabled_key_spawns_magic_lamp(self):
        self.env.pop("DEMIARCH_MAGIC_LAMP", None)
        self._write_config({"duration_ms": 200})
        self._minimize_and_restore()
        ev = self._lamp_events()
        self.assertTrue(any(e.startswith("LAMP:capture 0xa") for e in ev), ev)

    def test_env_opt_in_invokes_magic_lamp(self):
        self.env["DEMIARCH_MAGIC_LAMP"] = "1"
        self._minimize_and_restore()
        ev = self._lamp_events()
        self.assertTrue(any(e.startswith("LAMP:capture 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate minimize 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate restore 0xa") for e in ev), ev)

    def test_config_opt_in_invokes_magic_lamp(self):
        self.env.pop("DEMIARCH_MAGIC_LAMP", None)
        self._write_config({"enabled": True})
        self._minimize_and_restore()
        ev = self._lamp_events()
        self.assertTrue(any(e.startswith("LAMP:capture 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate minimize 0xa") for e in ev), ev)
        self.assertTrue(any(e.startswith("LAMP:animate restore 0xa") for e in ev), ev)

    def test_env_zero_overrides_config_opt_in(self):
        self.env["DEMIARCH_MAGIC_LAMP"] = "0"
        self._write_config({"enabled": True})
        self._minimize_and_restore()
        self.assertEqual(self._lamp_events(), [])

    def tearDown(self):
        self.tmp.cleanup()

    def _read_events(self):
        if not os.path.isfile(self.event_log):
            return []
        with open(self.event_log, "r", encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def test_minimize_and_restore_hook_ordering(self):
        r1 = subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        self.assertEqual(r1.returncode, 0)
        for _ in range(30):
            ev = self._read_events()
            if any("LAMP:animate minimize 0xa" in e for e in ev):
                break
            time.sleep(0.02)
        ev = self._read_events()
        cap_idx = next(i for i, e in enumerate(ev) if e.startswith("LAMP:capture 0xa --rect 120,80,900,600"))
        tag_idx = next(i for i, e in enumerate(ev) if "+demiarch-minimized" in e)
        anim_idx = next(i for i, e in enumerate(ev) if "LAMP:animate minimize 0xa --source 120,80,900,600 --workspace 1" in e)
        # The overlay starts before the window is hidden so its first frame covers it (#315).
        self.assertLess(cap_idx, anim_idx)
        self.assertLess(anim_idx, tag_idx)

        r2 = subprocess.run([MINIMIZE_SH_PATH, "restore", "0xa"], env=self.env, check=False)
        self.assertEqual(r2.returncode, 0)
        ev2 = self._read_events()
        rest_anim_idx = next(i for i, e in enumerate(ev2) if "LAMP:animate restore 0xa --source 120,80,900,600 --workspace 1" in e)
        untag_idx = next(i for i, e in enumerate(ev2) if "-demiarch-minimized" in e)
        self.assertLess(rest_anim_idx, untag_idx)

    def test_failing_magic_lamp_does_not_break_minimize_or_restore(self):
        self.env["STUB_LAMP_EXIT"] = "1"
        r1 = subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        self.assertEqual(r1.returncode, 0)
        with open(os.path.join(self.mock_dir, "clients.json"), encoding="utf-8") as fh:
            cl = json.load(fh)
        self.assertIn("demiarch-minimized", cl[0]["tags"])

        r2 = subprocess.run([MINIMIZE_SH_PATH, "restore", "0xa"], env=self.env, check=False)
        self.assertEqual(r2.returncode, 0)
        with open(os.path.join(self.mock_dir, "clients.json"), encoding="utf-8") as fh:
            cl2 = json.load(fh)
        self.assertNotIn("demiarch-minimized", cl2[0]["tags"])


    def test_restore_animation_is_bounded_by_timeout(self):
        timeout_log = os.path.join(self.tmp.name, "timeout.log")
        fake_timeout = os.path.join(self.bin_dir, "timeout")
        with open(fake_timeout, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "echo \"TIMEOUT:$*\" >> \"$TIMEOUT_LOG\"\n"
                "if [[ ${1:-} == -k ]]; then shift 2; fi\n"
                "shift\n"
                "exec \"$@\"\n"
            )
        os.chmod(fake_timeout, 0o755)
        self.env["TIMEOUT_LOG"] = timeout_log

        subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        for _ in range(30):
            if any("LAMP:animate minimize" in e for e in self._read_events()):
                break
            time.sleep(0.02)
        r2 = subprocess.run([MINIMIZE_SH_PATH, "restore", "0xa"], env=self.env, check=False, timeout=10)
        self.assertEqual(r2.returncode, 0)
        with open(timeout_log, encoding="utf-8") as fh:
            logged = fh.read()
        # The restore overlay runs in the background and may hold its final frame for up to
        # 1 s after an animation of up to 1.2 s, so its limit is 8 s (#315, #481).
        restore_lines = [ln for ln in logged.splitlines() if "animate restore 0xa" in ln]
        minimize_lines = [ln for ln in logged.splitlines() if "animate minimize 0xa" in ln]
        self.assertTrue(restore_lines and restore_lines[0].startswith("TIMEOUT:-k 0.5 8 "), logged)
        # Capture and the minimize overlay are bounded too (#315, #481).
        self.assertIn("TIMEOUT:-k 0.5 2.5 ", logged)
        self.assertTrue(minimize_lines and minimize_lines[0].startswith("TIMEOUT:-k 0.5 6 "), logged)
        with open(os.path.join(self.mock_dir, "clients.json"), encoding="utf-8") as fh:
            cl = json.load(fh)
        self.assertNotIn("demiarch-minimized", cl[0]["tags"])

    def test_hung_restore_animation_does_not_block_restore(self):
        with open(self.stub_lamp, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "echo \"LAMP:$*\" >> \"$EVENT_LOG\"\n"
                "if [[ ${1:-} == animate && ${2:-} == restore ]]; then sleep 30; fi\n"
                "exit 0\n"
            )
        os.chmod(self.stub_lamp, 0o755)
        subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        for _ in range(30):
            if any("LAMP:animate minimize" in e for e in self._read_events()):
                break
            time.sleep(0.02)
        started = time.time()
        r2 = subprocess.run([MINIMIZE_SH_PATH, "restore", "0xa"], env=self.env, check=False, timeout=8)
        elapsed = time.time() - started
        self.assertEqual(r2.returncode, 0)
        self.assertLess(elapsed, 6)
        with open(os.path.join(self.mock_dir, "clients.json"), encoding="utf-8") as fh:
            cl = json.load(fh)
        self.assertNotIn("demiarch-minimized", cl[0]["tags"])

    def test_disable_env_skips_magic_lamp(self):
        self.env["DEMIARCH_MAGIC_LAMP_DISABLE"] = "1"
        r1 = subprocess.run([MINIMIZE_SH_PATH, "minimize", "0xa"], env=self.env, check=False)
        self.assertEqual(r1.returncode, 0)
        ev = self._read_events()
        self.assertFalse(any(e.startswith("LAMP:") for e in ev))



class TestCaptureFixes(unittest.TestCase):
    """Regression tests for the magic-lamp capture, animation-option and overlay fixes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin_dir = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin_dir)
        self.calls = os.path.join(self.tmp.name, "grim-calls.log")
        self.saved = {k: os.environ.get(k) for k in ("PATH", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_STATE_HOME")}
        os.environ["PATH"] = self.bin_dir + os.pathsep + self.saved["PATH"]
        os.environ["WAYLAND_DISPLAY"] = "wayland-test"
        os.environ["XDG_RUNTIME_DIR"] = os.path.join(self.tmp.name, "run")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.tmp.name, "state")
        self._orig_hyprctl = ml._hyprctl_json
        ml._hyprctl_json = lambda args, timeout=0.35: None

    def tearDown(self):
        ml._hyprctl_json = self._orig_hyprctl
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _write_grim(self, body):
        path = os.path.join(self.bin_dir, "grim")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\n" + 'printf \'%s\\n\' "$*" >> "' + self.calls + '"\n' + body)
        os.chmod(path, 0o755)

    def _grim_calls(self):
        if not os.path.isfile(self.calls):
            return []
        with open(self.calls, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def _log_text(self):
        path = ml.log_file_path()
        if not os.path.isfile(path):
            return ""
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_default_capture_timeout_is_1000(self):
        self.assertEqual(ml.DEFAULT_CONFIG["capture_timeout_ms"], 1000)
        self.assertEqual(ml.load_config(path=os.path.join(self.tmp.name, "missing.json"))["capture_timeout_ms"], 1000)
        with open(DOCS_PATH, encoding="utf-8") as fh:
            docs = fh.read()
        self.assertNotIn('"capture_timeout_ms": 180', docs)
        self.assertIn('"capture_timeout_ms": 1000', docs)

    def test_grim_uses_uncompressed_png(self):
        self._write_grim('for a in "$@"; do out=$a; done\nprintf \'PNGDATA\' > "$out"\n')
        out = os.path.join(self.tmp.name, "frame.png")
        ok, path, method = ml.capture_window_frame("0xa", ml.Rect(10, 20, 300, 200), output_path=out)
        self.assertTrue(ok, method)
        self.assertEqual(method, "grim")
        calls = self._grim_calls()
        self.assertEqual(len(calls), 1)
        self.assertRegex(calls[0], r"^-l 0 -g 10,20 300x200 -t png \S+$")
        self.assertTrue(os.path.isfile(out))

    def test_grim_falls_back_when_compression_flag_rejected(self):
        self._write_grim(
            'for a in "$@"; do\n'
            '  if [[ $a == -l ]]; then echo "grim: invalid option -- \'l\'" >&2; exit 1; fi\n'
            "done\n"
            'for a in "$@"; do out=$a; done\nprintf \'PNGDATA\' > "$out"\n'
        )
        out = os.path.join(self.tmp.name, "frame.png")
        ok, _path, method = ml.capture_window_frame("0xa", ml.Rect(0, 0, 100, 50), output_path=out)
        self.assertTrue(ok, method)
        calls = self._grim_calls()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].startswith("-l 0 -g "))
        self.assertTrue(calls[1].startswith("-g "))
        self.assertIn("grim rejected -l 0", self._log_text())

    def test_grim_other_failures_do_not_retry_and_are_logged(self):
        self._write_grim('echo "failed to copy output" >&2\nexit 1\n')
        ok, _path, reason = ml.capture_window_frame("0xa", ml.Rect(0, 0, 100, 50))
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("capture_failed:grim"), reason)
        self.assertEqual(len(self._grim_calls()), 1)
        log = self._log_text()
        self.assertIn("capture 0xa failed", log)
        self.assertIn("failed to copy output", log)

    def test_capture_rect_is_clamped_to_monitor_bounds(self):
        self._write_grim('for a in "$@"; do out=$a; done\nprintf \'PNGDATA\' > "$out"\n')

        def fake(args, timeout=0.35):
            if args[0] == "clients":
                return [{"address": "0xa", "at": [-100, 50], "size": [800, 600],
                         "workspace": {"id": 1, "name": "1"}, "monitor": 0}]
            if args[0] == "monitors":
                return [{"id": 0, "name": "DP-1", "x": 0, "y": 0, "width": 3840, "height": 2160,
                         "scale": 2.0, "focused": True}]
            return None

        ml._hyprctl_json = fake
        ok, _path, method = ml.capture_window_frame("0xa", ml.Rect(-100, 50, 800, 600))
        self.assertTrue(ok, method)
        # Monitor is 3840x2160 at scale 2, i.e. 1920x1080 logical; left 100 px are off-screen.
        self.assertIn("-g 0,50 700x600 -t png", self._grim_calls()[0])

        # Bottom/right overflow is clamped too.
        ok, _path, method = ml.capture_window_frame("0xa", ml.Rect(1500, 900, 800, 600))
        self.assertTrue(ok, method)
        self.assertIn("-g 1500,900 420x180 -t png", self._grim_calls()[1])

        # Fully off-screen: no capture attempted.
        ok, _path, reason = ml.capture_window_frame("0xa", ml.Rect(5000, 50, 100, 100))
        self.assertFalse(ok)
        self.assertEqual(reason, "rect_outside_monitor")
        self.assertEqual(len(self._grim_calls()), 2)

    def test_capture_without_monitor_info_keeps_rect(self):
        self._write_grim('for a in "$@"; do out=$a; done\nprintf \'PNGDATA\' > "$out"\n')
        ok, _path, method = ml.capture_window_frame("0xa", ml.Rect(-40, 10, 200, 100))
        self.assertTrue(ok, method)
        self.assertIn("-g -40,10 200x100 -t png", self._grim_calls()[0])

    def test_animations_enabled_handles_bool_and_int(self):
        cases = [
            ({"option": "animations:enabled", "bool": True, "set": True}, True),
            ({"option": "animations:enabled", "bool": False, "set": True}, False),
            ({"option": "animations:enabled", "int": 1, "set": True}, True),
            ({"option": "animations:enabled", "int": 0, "set": True}, False),
            (None, True),
        ]
        for payload, expected in cases:
            ml._hyprctl_json = lambda args, timeout=0.35, payload=payload: payload
            self.assertIs(ml.hyprland_animations_enabled(), expected, payload)

    def test_animations_bool_false_skips_animation_plan(self):
        ml._hyprctl_json = lambda args, timeout=0.35: {"option": "animations:enabled", "bool": False, "set": True}
        cfg = dict(ml.DEFAULT_CONFIG)
        cfg["enabled"] = True  # opted in, so the Hyprland animations check is what decides
        plan = ml.plan_animation("minimize", "0xa", cfg, source_rect=ml.Rect(0, 0, 100, 100),
                                 target_rect=ml.Rect(10, 90, 20, 5))
        self.assertFalse(plan["ok"])
        self.assertEqual(plan["reason"], "hyprland_animations_disabled")

    def test_overlay_checks_layer_shell_supported_and_logs(self):
        import types

        image = os.path.join(self.tmp.name, "frame.png")
        with open(image, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        calls = []

        class FakeWindow:
            def __init__(self, *a, **k):
                calls.append("window")

        fake_gtk = types.SimpleNamespace(Window=FakeWindow, WindowType=types.SimpleNamespace(TOPLEVEL=0))
        fake_ls = types.SimpleNamespace(is_supported=lambda: False,
                                        init_for_window=lambda w: calls.append("init"))
        fake_cairo = types.ModuleType("cairo")
        fake_gi = types.ModuleType("gi")
        fake_repo = types.ModuleType("gi.repository")
        fake_gi.require_version = lambda *a: None
        fake_repo.Gtk = fake_gtk
        fake_repo.Gdk = types.SimpleNamespace()
        fake_repo.GLib = types.SimpleNamespace()
        fake_repo.GtkLayerShell = fake_ls
        fake_gi.repository = fake_repo
        names = ("cairo", "gi", "gi.repository")
        saved = {n: sys.modules.get(n) for n in names}
        sys.modules["cairo"] = fake_cairo
        sys.modules["gi"] = fake_gi
        sys.modules["gi.repository"] = fake_repo
        orig_preload = ml._preload_layer_shell
        ml._preload_layer_shell = lambda: True
        try:
            ok, reason = ml.play_gtk_overlay("0xa", "minimize", ml.Rect(0, 0, 100, 100),
                                             ml.Rect(10, 200, 20, 5), image, dict(ml.DEFAULT_CONFIG))
        finally:
            ml._preload_layer_shell = orig_preload
            for n, mod in saved.items():
                if mod is None:
                    sys.modules.pop(n, None)
                else:
                    sys.modules[n] = mod
        self.assertFalse(ok)
        self.assertEqual(reason, "layer_shell_unsupported")
        self.assertEqual(calls, [])
        self.assertIn("overlay minimize 0xa failed: layer_shell_unsupported", self._log_text())

    def test_overlay_error_without_wayland_is_logged(self):
        os.environ.pop("WAYLAND_DISPLAY", None)
        ok, reason = ml.play_gtk_overlay("0xb", "restore", ml.Rect(0, 0, 100, 100),
                                         ml.Rect(10, 200, 20, 5), None, dict(ml.DEFAULT_CONFIG))
        self.assertFalse(ok)
        self.assertEqual(reason, "no_wayland_display")
        self.assertIn("overlay restore 0xb failed: no_wayland_display", self._log_text())
        self.assertTrue(ml.log_file_path().endswith(os.path.join("demiarch", "magic-lamp", "magic-lamp.log")))



class TestOverlayPacingAndBackground(unittest.TestCase):
    """#481: frame-clock pacing and a transparent overlay window."""

    def test_default_duration_is_1000(self):
        self.assertEqual(ml.DEFAULT_CONFIG["duration_ms"], 1000)
        self.assertEqual(ml.DEFAULT_CONFIG["curve"], "ease_in_out_cubic")

    def test_frame_clock_time_and_fallback(self):
        import types

        clock = types.SimpleNamespace(get_frame_time=lambda: 2_500_000)
        self.assertEqual(ml.frame_clock_seconds(clock), 2.5)
        for missing in (None, object(), types.SimpleNamespace(get_frame_time=lambda: 0)):
            before = time.monotonic()
            now = ml.frame_clock_seconds(missing)
            self.assertTrue(before <= now <= time.monotonic())

    def test_start_frame_clock_hands_over_the_clock(self):
        import types

        callbacks = []
        win = types.SimpleNamespace(add_tick_callback=callbacks.append)
        holder = [None]
        seen = []
        self.assertTrue(ml.start_frame_clock(win, lambda: seen.append(holder[0]) or True, holder))
        clock = object()
        self.assertTrue(callbacks[0](win, clock))
        self.assertEqual(seen, [clock])

        self.assertFalse(ml.start_frame_clock(object(), lambda: True))

        def refuse(_cb):
            raise RuntimeError("no frame clock")

        self.assertFalse(ml.start_frame_clock(types.SimpleNamespace(add_tick_callback=refuse), lambda: True))

    def test_overlay_uses_frame_clock_before_timer(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("if not start_frame_clock(win, on_tick, frame_clock_holder):\n"
                      "            GLib.timeout_add(interval_ms, on_tick)", src)
        tick = src[src.index("def on_tick():"):src.index("def finish_after_final():")]
        self.assertIn("frame_clock_seconds(frame_clock_holder[0])", tick)

    def test_overlay_window_is_transparent_before_mapping(self):
        import types

        css = ml.OVERLAY_TRANSPARENT_CSS.decode()
        self.assertIn("window, window.background { background: transparent; background-color: transparent; "
                      "background-image: none; box-shadow: none; }", css)

        loaded, applied = [], []

        class Provider:
            def load_from_data(self, data):
                loaded.append(data)

        gtk = types.SimpleNamespace(
            CssProvider=Provider,
            STYLE_PROVIDER_PRIORITY_APPLICATION=600,
            StyleContext=types.SimpleNamespace(add_provider_for_screen=lambda *args: applied.append("screen")),
            StateFlags=types.SimpleNamespace(NORMAL=0),
        )
        win = types.SimpleNamespace(get_style_context=lambda: types.SimpleNamespace(
            add_provider=lambda *args: applied.append("window")))
        ml.apply_transparent_background(gtk, types.SimpleNamespace(), object(), win)
        self.assertEqual(loaded, [ml.OVERLAY_TRANSPARENT_CSS])
        self.assertEqual(applied, ["screen", "window"])

        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("def _play_gtk_overlay("):]
        self.assertLess(body.index("apply_transparent_background(Gtk, Gdk, screen, win)"),
                        body.index("win.show_all()"))


class TestWiringAndDocs(unittest.TestCase):
    def test_docs_cover_481_followup(self):
        with open(DOCS_PATH, encoding="utf-8") as fh:
            docs = fh.read()
        self.assertIn('"duration_ms": 1000', docs)
        self.assertNotIn("260", docs)
        self.assertIn("demiarch-minimize", docs)
        self.assertIn("xdg_toplevel.set_minimized", docs)

    def test_docs_cover_495_polish(self):
        with open(DOCS_PATH, encoding="utf-8") as fh:
            docs = fh.read()
        for needle in ('"slices": 48', '"borders": true', "--hold-settle-ms", "120 ms",
                       "borders-plus-plus", "hyprbars", "pinch"):
            self.assertIn(needle, docs)

    def test_profiles_link_magic_lamp(self):
        for prof in (FLOATING_PROFILE, TILING_PROFILE):
            with open(prof, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("shared/hypr/magic-lamp.py:hypr/magic-lamp.py", text)

    def test_rules_lua_has_magic_lamp_layer_rule(self):
        with open(RULES_LUA_PATH, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('name = "magic-lamp-overlay"', text)
        self.assertIn('namespace = "^demiarch-magic-lamp$"', text)
        self.assertIn("no_anim = true", text)

    def test_docs_note_enabled_by_default_after_release(self):
        with open(DOCS_PATH, encoding="utf-8") as fh:
            docs = fh.read()
        self.assertNotIn("Disabled by default in v0.1.24", docs)
        self.assertIn("enabled by default again after v0.1.24", docs)
        self.assertIn("DEMIARCH_MAGIC_LAMP=0", docs)
        self.assertIn("DEMIARCH_MAGIC_LAMP_DISABLE=1", docs)
        self.assertIn('"enabled": false', docs)
        self.assertIn("no_anim", docs)

    def test_docs_exist_and_linked(self):
        self.assertTrue(os.path.isfile(DOCS_PATH))
        with open(DOCS_README, encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn("magic-lamp.md", readme)


class TestCaptureWithoutCursor(unittest.TestCase):
    FAKE_DAEMON = r"""
import fcntl, json, os, signal, sys
runtime = os.environ["XDG_RUNTIME_DIR"]
lock = open(os.path.join(runtime, "demiarch-cursor-trails.lock"), "w")
fcntl.flock(lock, fcntl.LOCK_EX)
lock.write(str(os.getpid()))
lock.flush()

def publish(*_args):
    reason = "capture" if os.path.exists(os.path.join(
        runtime, "demiarch-cursor-trails.capture-pause")) else "idle"
    tmp = os.path.join(runtime, "status.tmp")
    with open(tmp, "w") as fh:
        json.dump({"reason": reason, "pid": os.getpid()}, fh)
    os.replace(tmp, os.path.join(runtime, "demiarch-cursor-trails.json"))

if sys.argv[1] == "normal":
    signal.signal(signal.SIGRTMIN, publish)
elif sys.argv[1] == "silent":
    signal.signal(signal.SIGRTMIN, lambda *_args: None)
publish()
print("ready", flush=True)
while True:
    signal.pause()
"""

    def setUp(self):
        import contextlib
        from unittest import mock
        from pathlib import Path
        self.mock = mock
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.runtime = self.base / "runtime"
        self.runtime.mkdir()
        self.pause = self.runtime / "demiarch-cursor-trails.capture-pause"
        self.out = self.base / "frame.png"
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": str(self.runtime),
            "XDG_STATE_HOME": str(self.base / "state"),
            "WAYLAND_DISPLAY": "wayland-test",
        }))
        self.invisible = False
        self.known_cursor = True
        self.cursor_writes = []
        self.position = [100, 100]
        self.warps = []
        self.zoomed = False
        self.addCleanup(lambda: self.assertEqual(self.cursor_writes, [], "capture wrote cursor invisibility"))
        self.captures = []
        self.outcome = "ok"
        self.hide_failure = None
        self.daemons = []
        which = lambda name, *a, **kw: "/usr/bin/" + name if name in (
            "grim", "wayshot", "hyprctl") else None
        self.stack.enter_context(mock.patch.object(ml.shutil, "which", side_effect=which))
        self.stack.enter_context(mock.patch.object(ml, "_capture_bounds", return_value=None))
        self.stack.enter_context(mock.patch.object(
            ml, "_hyprctl_json", side_effect=self.query))
        self.stack.enter_context(mock.patch.object(ml.subprocess, "run", side_effect=self.run_command))

    def stop_process(self, proc):
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        if proc.stdout:
            proc.stdout.close()

    def start_daemon(self, mode="normal"):
        import subprocess as sp
        script = self.base / "cursor_trails_daemon.py"
        script.write_text(self.FAKE_DAEMON)
        proc = sp.Popen([sys.executable, "-B", str(script), mode],
                        env=dict(os.environ), stdout=sp.PIPE, text=True)
        self.stack.callback(self.stop_process, proc)
        import select
        ready, _, _ = select.select([proc.stdout], [], [], 3)
        self.assertTrue(ready, "fake cursor trails daemon did not start")
        self.assertEqual(proc.stdout.readline().strip(), "ready")
        return proc

    def query(self, args, timeout=0.35):
        if self.known_cursor:
            if args == ["getoption", "cursor:no_hardware_cursors"]:
                return {"int": 1}
            if args == ["monitors"]:
                return [{"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1,
                         "refreshRate": 120, "focused": True, "hardwareCursorsInUse": False}]
            if args == ["cursorpos"]:
                return {"x": self.position[0], "y": self.position[1]}
        return None

    def trails_reason(self):
        path = self.runtime / "demiarch-cursor-trails.json"
        return json.loads(path.read_text())["reason"] if path.exists() else None

    def run_command(self, cmd, **kwargs):
        cmd = list(cmd)
        if cmd[:1] == ["hyprctl"]:
            text = " ".join(str(part) for part in cmd)
            if "invisible" in text:
                self.cursor_writes.append(text)
                self.fail("capture must not write cursor invisibility")
            if "hl.dsp.cursor.move" in text:
                import re
                match = re.search(r"x = ([-\d.]+), y = ([-\d.]+)", text)
                self.assertIsNotNone(match)
                self.position = [float(match.group(1)), float(match.group(2))]
                self.warps.append(tuple(self.position))
                return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
        self.assertIn(cmd[0], ("grim", "wayshot"))
        self.captures.append({
            "cmd": cmd,
            "pause": self.pause.read_text().strip() if self.pause.exists() else None,
            "trails": self.trails_reason(),
            "position": tuple(self.position),
        })
        if self.outcome == "raise":
            raise RuntimeError("capture interrupted")
        if self.outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if self.outcome == "terminate":
            import signal
            os.kill(os.getpid(), signal.SIGTERM)
        if self.outcome == "old-grim" and "-l" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "grim: invalid option -- 'l'")
        with open(cmd[-1], "wb") as fh:
            fh.write(b"PNGDATA")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def capture(self, backend="grim"):
        return ml._capture_window_frame(
            "0xa", ml.Rect(10, 20, 300, 200), output_path=str(self.out), backend=backend)

    def wait_trails(self, reason):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.trails_reason() == reason:
                return
            time.sleep(0.005)
        self.fail(f"cursor trails did not become {reason}: {self.trails_reason()}")

    def test_capture_commands_never_include_cursor(self):
        for outcome, backend in (("ok", "grim"), ("old-grim", "grim"), ("ok", "wayshot")):
            with self.subTest(outcome=outcome, backend=backend):
                self.captures.clear()
                self.outcome = outcome
                self.assertTrue(self.capture(backend)[0])
                self.assertEqual(len(self.captures), 2 if outcome == "old-grim" else 1)
                for item in self.captures:
                    self.assertNotIn("-c", item["cmd"])
                    self.assertNotIn("--cursor", item["cmd"])
                    self.assertNotIn("-cursor", item["cmd"])

    def test_trails_and_cursor_are_hidden_during_capture_and_restored(self):
        proc = self.start_daemon()
        for outcome in ("ok", "raise", "timeout"):
            with self.subTest(outcome=outcome):
                self.captures.clear()
                self.outcome = outcome
                if outcome == "raise":
                    with self.assertRaisesRegex(RuntimeError, "capture interrupted"):
                        self.capture()
                else:
                    self.assertEqual(self.capture()[0], outcome == "ok")
                self.assertEqual(len(self.captures), 1)
                seen = self.captures[0]
                self.assertEqual(seen["pause"], str(os.getpid()))
                self.assertEqual(seen["trails"], "capture")
                self.assertEqual(seen["position"], (100, 317))
                self.assertFalse(self.pause.exists())
                self.assertEqual(self.position, [100, 100])
                self.wait_trails("idle")
                self.assertIsNone(proc.poll())
        self.assertEqual(self.warps, [(100, 317), (100, 100)] * 3)

    def test_capture_never_reads_or_writes_cursor_invisibility(self):
        queries = []

        def query(args, timeout=0.35):
            queries.append(list(args))
            if args == ["getoption", "cursor:zoom_factor"] and self.zoomed:
                return {"float": 2.0}
            return self.query(args, timeout=timeout)

        for known in (True, False):
            for outcome in ("ok", "raise"):
                for zoomed in (False, True):
                    with self.subTest(known=known, outcome=outcome, zoomed=zoomed):
                        self.known_cursor = known
                        self.outcome = outcome
                        self.zoomed = zoomed
                        self.warps.clear()
                        with self.mock.patch.object(ml, "_hyprctl_json", side_effect=query):
                            if outcome == "raise":
                                with self.assertRaises(RuntimeError):
                                    self.capture()
                            else:
                                self.assertTrue(self.capture()[0])
                        self.assertEqual(self.cursor_writes, [])
                        self.assertEqual(self.position, [100, 100])
                        if zoomed:
                            self.assertEqual(self.warps, [])
                            self.assertEqual(self.captures[-1]["position"], (100, 100))
        self.assertFalse(any("invisible" in " ".join(args) for args in queries))

    def test_zoomed_capture_does_not_wait_or_move_cursor(self):
        def query(args, timeout=0.35):
            if args == ["getoption", "cursor:zoom_factor"]:
                return {"float": 2.0}
            return self.query(args, timeout=timeout)

        with self.mock.patch.object(ml, "_hyprctl_json", side_effect=query), \
                self.mock.patch.object(ml.time, "sleep") as sleep:
            self.assertTrue(self.capture()[0])
        sleep.assert_not_called()
        self.assertEqual(self.warps, [])
        self.assertEqual(len(self.captures), 1)
        self.assertEqual(self.cursor_writes, [])

    def test_magic_lamp_source_has_no_cursor_invisibility_writes(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("cursor:invisible", source)
        self.assertNotIn("invisible = ", source)

    def test_termination_during_capture_restores_cursor_and_trails(self):
        import signal
        self.start_daemon()
        original = signal.getsignal(signal.SIGTERM)
        # Use the default disposition, as the standalone capture command does.
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        guard = []
        try:
            self.outcome = "terminate"

            def command(cmd, **kwargs):
                if cmd[0] == "grim":
                    # Never send a terminating signal unless the capture handler is active.
                    guard.append(signal.getsignal(signal.SIGTERM) not in (
                        signal.SIG_DFL, signal.SIG_IGN))
                    self.assertTrue(guard[-1])
                return self.run_command(cmd, **kwargs)

            with self.mock.patch.object(ml.subprocess, "run", side_effect=command):
                with self.assertRaises(SystemExit) as ctx:
                    self.capture()
            self.assertEqual(ctx.exception.code, 128 + signal.SIGTERM)
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)
        finally:
            signal.signal(signal.SIGTERM, original)
        self.assertEqual(self.warps, [(100, 317), (100, 100)])
        self.assertEqual(self.position, [100, 100])
        self.assertFalse(self.pause.exists())
        self.wait_trails("idle")

    def test_missing_or_old_daemon_does_not_wait_or_receive_signal(self):
        with self.mock.patch.object(ml.time, "sleep") as sleep:
            self.known_cursor = False
            self.assertTrue(self.capture()[0])
            sleep.assert_not_called()
        self.assertFalse(self.pause.exists())
        proc = self.start_daemon("old")
        with self.mock.patch.object(ml, "_signal_trails_daemon") as send:
            self.assertTrue(self.capture()[0])
            send.assert_not_called()
        self.assertIsNone(proc.poll())
        self.assertFalse(self.pause.exists())

    def test_unresponsive_daemon_has_bounded_wait(self):
        self.start_daemon("silent")
        started = time.monotonic()
        self.assertTrue(self.capture()[0])
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.30 + ml.CAPTURE_WARP_LIMIT_S)
        self.assertFalse(self.pause.exists())
        self.assertEqual(self.position, [100, 100])

    def test_capture_waits_for_monitor_frames(self):
        cases = (
            ([{"focused": False, "refreshRate": 30, "x": 3000}, {"focused": True, "refreshRate": 120}],
             2.0 / 120),
            ([{"focused": True, "refreshRate": 144}], 2.0 / 144),
            (None, 2.0 / 60),
            ([{"focused": False, "refreshRate": 144, "x": 3000}, {"focused": True}], 2.0 / 60),
            ([{"focused": True, "refreshRate": 0}], 2.0 / 60),
        )
        for monitors, frame_wait in cases:
            for outcome in ("ok", "raise"):
                with self.subTest(monitors=monitors, outcome=outcome):
                    self.outcome = outcome
                    now = [100.0]
                    events = []

                    if monitors is not None:
                        monitors = [
                            dict({"x": 0, "y": 0, "width": 1920, "height": 1080,
                                  "scale": 1, "hardwareCursorsInUse": False}, **m)
                            for m in monitors
                        ]

                    def query(args, timeout=0.35):
                        if args == ["monitors"]:
                            return monitors
                        return self.query(args, timeout=timeout)

                    def sleep(seconds):
                        events.append(("sleep", round(seconds, 6)))
                        now[0] += seconds

                    def command(cmd, **kwargs):
                        if cmd[:2] == ["hyprctl", "eval"]:
                            events.append(("restore",) if ("capture",) in events else ("warp",))
                        else:
                            events.append(("capture",))
                        return self.run_command(cmd, **kwargs)

                    with self.mock.patch.object(ml, "_hyprctl_json", side_effect=query), \
                            self.mock.patch.object(ml.subprocess, "run", side_effect=command), \
                            self.mock.patch.object(ml.time, "monotonic", side_effect=lambda: now[0]), \
                            self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
                        if outcome == "raise":
                            with self.assertRaisesRegex(RuntimeError, "capture interrupted"):
                                self.capture()
                        else:
                            self.assertTrue(self.capture()[0])
                    expected = [("capture",)] if monitors is None else [
                        ("warp",),
                        ("sleep", round(frame_wait, 6)),
                        ("capture",),
                        ("restore",),
                    ]
                    self.assertEqual(events, expected)
                    for flag in ("-c", "--cursor", "-cursor"):
                        self.assertNotIn(flag, self.captures[-1]["cmd"])

    def test_termination_while_waiting_for_cursor_restores_it(self):
        import signal
        original = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

        def sleep(_seconds):
            self.assertNotIn(signal.getsignal(signal.SIGTERM), (signal.SIG_DFL, signal.SIG_IGN))
            os.kill(os.getpid(), signal.SIGTERM)

        try:
            with self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
                with self.assertRaises(SystemExit) as ctx:
                    self.capture()
        finally:
            signal.signal(signal.SIGTERM, original)
        self.assertEqual(ctx.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(self.captures, [])
        self.assertEqual(self.warps, [(100, 317), (100, 100)])

    def cursor_path_capture(self, mode, monitors, outcome="ok", cursor=None, warp_failure=None):
        self.outcome = outcome
        events = []
        position = list(cursor or [100, 100])

        def query(args, timeout=0.35):
            events.append(("query", " ".join(args)))
            if args == ["getoption", "cursor:no_hardware_cursors"]:
                return None if mode is None else {"int": mode}
            if args == ["monitors"]:
                return monitors
            if args == ["cursorpos"]:
                return {"x": position[0], "y": position[1]}
            if args == ["getoption", "cursor:zoom_factor"]:
                return {"float": 1.0}
            return self.query(args, timeout=timeout)

        def sleep(seconds):
            events.append(("sleep", round(seconds, 6)))

        def command(cmd, **kwargs):
            if cmd[:2] == ["hyprctl", "eval"]:
                if "hl.dsp.cursor.move" in cmd[2]:
                    import re
                    match = re.search(r"x = ([-\d.]+), y = ([-\d.]+)", cmd[2])
                    self.assertIsNotNone(match)
                    position[:] = [float(match.group(1)), float(match.group(2))]
                    events.append(("warp", position[0], position[1]))
                    if warp_failure and len([e for e in events if e[0] == "warp"]) == 1:
                        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
                    return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
                events.append(("invisible", cmd))
                return self.run_command(cmd, **kwargs)
            else:
                events.append(("capture", position[0], position[1]))
            return self.run_command(cmd, **kwargs)

        with self.mock.patch.dict(os.environ, {"HYPRCURSOR_SIZE": "24", "XCURSOR_SIZE": "24"}), \
                self.mock.patch.object(ml, "_hyprctl_json", side_effect=query), \
                self.mock.patch.object(ml.subprocess, "run", side_effect=command), \
                self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
            if outcome == "raise":
                with self.assertRaisesRegex(RuntimeError, "capture interrupted"):
                    self.capture()
            else:
                self.assertTrue(self.capture()[0])
        return [e for e in events if e[0] != "query"], events

    @staticmethod
    def cursor_monitor(**changes):
        monitor = {"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1,
                   "transform": 0, "refreshRate": 120, "focused": True,
                   "hardwareCursorsInUse": True}
        monitor.update(changes)
        return monitor

    def test_hardware_cursor_captures_without_hiding_or_waiting(self):
        for mode in (0, 2):
            with self.subTest(mode=mode):
                actions, events = self.cursor_path_capture(mode, [self.cursor_monitor()])
                self.assertEqual(actions, [("capture", 100, 100)])
                self.assertNotIn(("query", "getoption cursor:invisible"), events)
                self.assertEqual(self.cursor_writes, [])

    def test_cursor_mode_detection_uses_software_path_when_unknown(self):
        missing = self.cursor_monitor()
        del missing["hardwareCursorsInUse"]
        cases = (
            (1, [self.cursor_monitor()]),
            (0, [self.cursor_monitor(hardwareCursorsInUse=False)]),
            (2, [self.cursor_monitor(hardwareCursorsInUse=False)]),
            (2, [missing]),
            (None, [self.cursor_monitor()]),
            (3, [self.cursor_monitor()]),
        )
        for mode, monitors in cases:
            with self.subTest(mode=mode, monitors=monitors):
                actions, _ = self.cursor_path_capture(mode, monitors)
                self.assertEqual([a[0] for a in actions], ["warp", "sleep", "capture", "warp"])
        actions, _ = self.cursor_path_capture(2, [self.cursor_monitor(x=3000)])
        self.assertEqual([a[0] for a in actions], ["warp", "sleep", "capture", "warp"])
        for monitors in (None, []):
            with self.subTest(monitors=monitors):
                actions, _ = self.cursor_path_capture(2, monitors)
                self.assertEqual(actions, [("capture", 100, 100)])
                self.assertEqual(self.cursor_writes, [])

    def test_software_cursor_warps_out_and_back_on_success_and_error(self):
        monitor = self.cursor_monitor(hardwareCursorsInUse=False)
        for outcome in ("ok", "raise"):
            with self.subTest(outcome=outcome):
                actions, _ = self.cursor_path_capture(1, [monitor], outcome=outcome)
                # Left of and above the capture don't fit on the monitor; use the nearest side.
                expected = (100, 317)
                self.assertEqual(actions, [
                    ("warp", *expected),
                    ("sleep", round(2.0 / 120, 6)),
                    ("capture", *expected),
                    ("warp", 100, 100),
                ])
                self.assertEqual(self.cursor_writes, [])

    def test_software_cursor_outside_region_is_left_alone(self):
        actions, _ = self.cursor_path_capture(
            1, [self.cursor_monitor(hardwareCursorsInUse=False)], cursor=[1500, 900])
        self.assertEqual(actions, [("capture", 1500, 900)])

    def test_warp_uses_another_monitor_or_captures_directly_when_no_room(self):
        tiny = self.cursor_monitor(width=320, height=240, hardwareCursorsInUse=False)
        second = self.cursor_monitor(x=320, focused=False, hardwareCursorsInUse=False)
        actions, _ = self.cursor_path_capture(1, [tiny, second])
        self.assertEqual(actions[0][0], "warp")
        self.assertGreaterEqual(actions[0][1], 320)
        self.assertEqual(actions[-1], ("warp", 100, 100))

        actions, _ = self.cursor_path_capture(1, [tiny])
        self.assertEqual(actions, [("capture", 100, 100)])
        self.assertEqual(self.cursor_writes, [])

        actions, _ = self.cursor_path_capture(
            1, [self.cursor_monitor(hardwareCursorsInUse=False)], warp_failure=True)
        self.assertEqual([a[0] for a in actions], ["warp", "warp", "capture"])
        self.assertEqual(actions[1], ("warp", 100, 100))
        self.assertEqual(self.cursor_writes, [])

    def test_termination_while_cursor_is_warped_restores_position(self):
        import signal
        original = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

        def sleep(_seconds):
            self.assertNotIn(signal.getsignal(signal.SIGTERM), (signal.SIG_DFL, signal.SIG_IGN))
            os.kill(os.getpid(), signal.SIGTERM)

        try:
            monitor = self.cursor_monitor(hardwareCursorsInUse=False)
            queries = {
                "cursor:no_hardware_cursors": {"int": 1},
                "cursor:zoom_factor": {"float": 1.0},
            }
            def query(args, timeout=0.35):
                if args == ["monitors"]:
                    return [monitor]
                if args == ["cursorpos"]:
                    return {"x": 100, "y": 100}
                return queries.get(args[-1])

            with self.mock.patch.object(ml, "_hyprctl_json", side_effect=query), \
                    self.mock.patch.object(ml, "_warp_cursor_for_capture", return_value=True) as warp, \
                    self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
                with self.assertRaises(SystemExit):
                    self.capture()
                self.assertEqual(warp.call_count, 2)
                self.assertEqual(warp.call_args_list[-1].args[0], (100, 100))
        finally:
            signal.signal(signal.SIGTERM, original)
        self.assertEqual(self.captures, [])

    def test_dynamic_cursors_override_hardware_detection(self):
        loaded = [{"name": "dynamic-cursors"}]
        cases = (
            (loaded, True, "tilt", "warp"),
            (loaded, True, "rotate", "warp"),
            (loaded, True, "stretch", "warp"),
            (loaded, True, "none", "capture"),
            (loaded, False, "stretch", "capture"),
            ([], True, "stretch", "capture"),
            ([{"name": "hyprfocus"}], True, "stretch", "capture"),
            (loaded, True, None, "warp"),
        )
        original_query = self.query
        for plugins, enabled, mode, expected in cases:
            with self.subTest(plugins=plugins, enabled=enabled, mode=mode):
                def query(args, timeout=0.35):
                    if args == ["plugin", "list"]:
                        return plugins
                    if args == ["getoption", "plugin:dynamic-cursors:enabled"]:
                        return {"bool": enabled}
                    if args == ["getoption", "plugin:dynamic-cursors:mode"]:
                        return None if mode is None else {"str": mode}
                    return original_query(args, timeout=timeout)

                with self.mock.patch.object(self, "query", side_effect=query):
                    actions, _ = self.cursor_path_capture(0, [self.cursor_monitor()])
                self.assertEqual(actions[0][0], expected)
                if expected == "warp":
                    self.assertEqual(actions[-1], ("warp", 100, 100))
                    self.assertEqual(self.cursor_writes, [])

    def test_warp_polls_position_before_waiting_for_a_frame(self):
        sequence = []
        positions = [{"x": 100, "y": 100}, {"x": 101, "y": 316}]

        # cursor_path_capture answers cursorpos itself, so patch the polling helper's
        # position source through a wrapper around the warp confirmation.
        original_wait = ml._wait_for_capture_warp

        def wait(state, monitors, rect):
            outer = ml._hyprctl_json

            def delayed(args, timeout=0.35):
                if args == ["cursorpos"] and positions:
                    value = positions.pop(0)
                    sequence.append("old" if value["y"] == 100 else "confirmed")
                    return value
                return outer(args, timeout=timeout)

            with self.mock.patch.object(ml, "_hyprctl_json", side_effect=delayed):
                result = original_wait(state, monitors, rect)
            sequence.append(result)
            return result

        with self.mock.patch.object(ml, "_wait_for_capture_warp", side_effect=wait):
            actions, _ = self.cursor_path_capture(
                1, [self.cursor_monitor(hardwareCursorsInUse=False)])
        self.assertEqual(sequence, ["old", "confirmed", True])
        self.assertEqual(actions, [
            ("warp", 100, 317),
            ("sleep", 0.005),
            ("sleep", round(2.0 / 120, 6)),
            ("capture", 100, 317),
            ("warp", 100, 100),
        ])

    def test_unconfirmed_warp_hits_cap_captures_and_warps_back(self):
        for outcome in ("ok", "raise"):
            with self.subTest(outcome=outcome):
                self.cursor_writes.clear()
                original_wait = ml._wait_for_capture_warp
                clock = [time.monotonic()]
                polls = []

                def wait(state, monitors, rect):
                    def never(args, timeout=0.35):
                        polls.append(timeout)
                        return {"x": 100, "y": 100}

                    def sleep(seconds):
                        clock[0] += seconds

                    state["warp_deadline"] = clock[0] + ml.CAPTURE_WARP_LIMIT_S
                    with self.mock.patch.object(ml, "_hyprctl_json", side_effect=never), \
                            self.mock.patch.object(ml.time, "monotonic", side_effect=lambda: clock[0]), \
                            self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
                        begin = clock[0]
                        result = original_wait(state, monitors, rect)
                        self.assertLessEqual(clock[0] - begin, 0.100001)
                        self.assertFalse(result)
                        return result

                with self.mock.patch.object(ml, "_wait_for_capture_warp", side_effect=wait):
                    actions, _ = self.cursor_path_capture(
                        1, [self.cursor_monitor(hardwareCursorsInUse=False)], outcome=outcome)
                self.assertEqual(actions, [
                    ("warp", 100, 317),
                    ("capture", 100, 317),
                    ("warp", 100, 100),
                ])
                self.assertEqual(self.cursor_writes, [])
                self.assertTrue(polls)
                self.assertTrue(all(0 < p <= 0.1 for p in polls))

    def test_capture_waits_until_trails_layer_is_unmapped(self):
        self.start_daemon()
        layers = [
            {"DP-1": {"levels": {"3": [{"namespace": "demiarch-cursor-trails"}]}}},
            {"DP-1": {"levels": {"3": [{"namespace": "demiarch-bar"}]}}},
        ]
        events = []
        original_query = self.query

        def query(args, timeout=0.35):
            if args == ["layers"]:
                events.append(("layers", self.trails_reason()))
                return layers.pop(0)
            return original_query(args, timeout=timeout)

        def command(cmd, **kwargs):
            if cmd[0] == "grim":
                events.append(("capture", len(layers)))
            return self.run_command(cmd, **kwargs)

        real_sleep = time.sleep

        def sleep(seconds):
            events.append(("sleep", round(seconds, 6)))
            real_sleep(min(seconds, 0.005))

        with self.mock.patch.object(self, "query", side_effect=query):
            def monitor_query(args, timeout=0.35):
                if args == ["getoption", "cursor:no_hardware_cursors"]:
                    return {"int": 0}
                if args == ["monitors"]:
                    return [self.cursor_monitor()]
                return self.query(args, timeout=timeout)

            with self.mock.patch.object(ml, "_hyprctl_json", side_effect=monitor_query), \
                    self.mock.patch.object(ml.subprocess, "run", side_effect=command), \
                    self.mock.patch.object(ml.time, "sleep", side_effect=sleep):
                self.assertTrue(self.capture()[0])

        observed = [e for e in events if e[0] != "sleep" or e[1] != 0.005]
        self.assertEqual(len(observed), 4)
        self.assertEqual(observed[:2] + observed[3:], [
            ("layers", "capture"),
            ("layers", "capture"),
            ("capture", 0),
        ])
        self.assertEqual(observed[2][0], "sleep")
        self.assertGreater(observed[2][1], 0)
        self.assertLessEqual(observed[2][1], 2.0 / 120)
        self.assertEqual(self.cursor_writes, [])
        self.assertFalse(self.pause.exists())
        self.wait_trails("idle")

    def test_overlay_input_region_stays_empty(self):
        import ast
        import types
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)
        overlay = next(n for n in tree.body
                       if isinstance(n, ast.FunctionDef) and n.name == "_play_gtk_overlay")
        helper = next(n for n in ast.walk(overlay)
                      if isinstance(n, ast.FunctionDef) and n.name == "apply_click_through")

        class Region:
            def __init__(self, *args):
                self.empty = not args

        env = {"cairo": types.SimpleNamespace(Region=Region)}
        module = ast.fix_missing_locations(ast.Module(body=[helper], type_ignores=[]))
        exec(compile(module, MAGIC_LAMP_PATH, "exec"), env)
        widget = self.mock.Mock()
        env["apply_click_through"](widget)
        env["apply_click_through"](widget, object())
        self.assertEqual(widget.input_shape_combine_region.call_count, 2)
        for call in widget.input_shape_combine_region.call_args_list:
            self.assertTrue(call.args[0].empty)

        for event in ("realize", "size-allocate"):
            self.assertIn(f'win.connect("{event}", apply_click_through)', src)
        self.assertIn("apply_click_through(win)", src)
        assignments = [n for n in ast.walk(overlay)
                       if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                       and n.func.attr in ("input_shape_combine_region", "set_input_region")]
        self.assertEqual(len(assignments), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
