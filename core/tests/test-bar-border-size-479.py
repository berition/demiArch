#!/usr/bin/env python3
"""demiarch-bar follows Hyprland's general:border_size (demiArch #479)."""
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
BAR_PY = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "demiarch-bar.py")
VISUALS = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "visuals.lua")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_479_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_479_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar_479", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()


class FakeHyprctl:
    """Stand-in for hyprctl_json answering getoption general:border_size."""

    def __init__(self, border=None, payload=None):
        self.border = border
        self.payload = payload
        self.calls = []

    def __call__(self, args, timeout=2.0):
        self.calls.append(list(args))
        if args == ["getoption", "general:border_size"]:
            if self.payload is not None:
                return self.payload
            if self.border is None:
                return None
            if isinstance(self.border, float):
                return {"option": "general:border_size", "float": self.border, "set": True}
            return {"option": "general:border_size", "int": self.border, "set": True}
        if args == ["getoption", "decoration:rounding"]:
            return {"option": "decoration:rounding", "int": 7, "set": True}
        if args == ["getoption", "decoration:rounding_power"]:
            return {"option": "decoration:rounding_power", "float": 10.0, "set": True}
        return None


class HyprctlMixin:
    def set_hyprctl(self, fake):
        orig = bar.hyprctl_json
        bar.hyprctl_json = fake
        self.addCleanup(setattr, bar, "hyprctl_json", orig)
        return fake

    def write_json(self, path, data):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def read_json(self, path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)


class TestReadHyprlandBorderSize(HyprctlMixin, unittest.TestCase):
    def test_shipped_visuals_lua_border_size(self):
        self.assertEqual(bar.parse_visuals_lua_border_size(VISUALS), 3.0)

    def test_reads_int_and_float_live_values(self):
        self.set_hyprctl(FakeHyprctl(border=2))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), 2.0)
        self.set_hyprctl(FakeHyprctl(border=4.5))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), 4.5)

    def test_zero_is_kept(self):
        self.set_hyprctl(FakeHyprctl(border=0))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), 0.0)

    def test_missing_hyprctl_falls_back_to_visuals_lua(self):
        self.set_hyprctl(FakeHyprctl(border=None))
        with tempfile.TemporaryDirectory() as tmp:
            custom = os.path.join(tmp, "visuals.lua")
            with open(custom, "w", encoding="utf-8") as fh:
                fh.write("hl.config({\n  general = {\n    border_size = 5,\n    gaps_in = 8,\n  },\n})\n")
            self.assertEqual(bar.read_hyprland_border_size(custom), 5.0)
            self.assertEqual(
                bar.read_hyprland_border_size(os.path.join(tmp, "missing.lua")), bar.BORDER_SIZE
            )

    def test_error_payloads_fall_back(self):
        for payload in ({"error": "no such option"}, {"custom": "3"}, "garbage", [], {"int": True}):
            self.set_hyprctl(FakeHyprctl(payload=payload))
            self.assertEqual(bar.read_hyprland_border_size(VISUALS), 3.0, payload)
        self.set_hyprctl(FakeHyprctl(payload={"float": float("nan")}))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), 3.0)

    def test_clamps_negative_and_large_values(self):
        self.set_hyprctl(FakeHyprctl(border=-3))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), 0.0)
        self.set_hyprctl(FakeHyprctl(border=20))
        self.assertEqual(bar.read_hyprland_border_size(VISUALS), bar.MAX_BAR_BORDER_SIZE)
        self.assertEqual(bar.MAX_BAR_BORDER_SIZE, 8.0)


class TestBorderSizeConfigResolution(HyprctlMixin, unittest.TestCase):
    def test_follows_hyprland_when_bar_json_has_no_override(self):
        self.set_hyprctl(FakeHyprctl(border=1))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 1.0)
            self.write_json(path, {"auto_hide": True})
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 1.0)
            # Without resolving (CLI get/status) the default is reported.
            self.assertEqual(bar.load_config(path)["border_size"], 3.0)

    def test_legacy_saved_default_follows_hyprland(self):
        self.set_hyprctl(FakeHyprctl(border=6))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.write_json(path, {"border_size": 3.0, "auto_hide": False, "version": 1})
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 6.0)

    def test_explicit_overrides_win(self):
        self.set_hyprctl(FakeHyprctl(border=6))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.write_json(path, {"border_size": 2.0})
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 2.0)
            self.write_json(path, {"border_size": 0})
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 0.0)
            self.write_json(path, {"border_size": 3.0, "border_size_explicit": True})
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 3.0)

    def test_live_reload_picks_up_changed_border_size(self):
        fake = self.set_hyprctl(FakeHyprctl(border=3))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.write_json(path, {"border_size": 3.0})
            before = bar.load_config(path, resolve_hyprland=True)
            self.assertEqual(before["border_size"], 3.0)
            # Hyprland reloads after general:border_size changes; configreloaded re-runs load_config.
            fake.border = 5
            after = bar.load_config(path, resolve_hyprland=True)
            self.assertEqual(after["border_size"], 5.0)
            self.assertEqual(bar.outer_ring_width(after), 5.0)
            fake.border = 0
            off = bar.load_config(path, resolve_hyprland=True)
            self.assertEqual(off["border_size"], 0.0)
            self.assertEqual(bar.outer_ring_width(off), 0.0)
        st = bar.HyprlandState(workspace_count=5)
        self.assertIn("config", st.apply_event("configreloaded>>"))

    def test_set_border_size_marks_override_and_unrelated_save_drops_legacy(self):
        self.set_hyprctl(FakeHyprctl(border=6))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.write_json(path, {"border_size": 3.0, "rounding": 7.0, "rounding_power": 2.0})
            cfg = bar.load_config(path)
            cfg["auto_hide"] = True
            bar.save_config(cfg, path)
            saved = self.read_json(path)
            self.assertNotIn("border_size", saved)
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 6.0)

            updated = bar.set_config_key(bar.load_config(path), "border_size", "3")
            bar.save_config(updated, path, explicit_keys=("border_size",))
            saved = self.read_json(path)
            self.assertEqual(saved["border_size"], 3.0)
            self.assertTrue(saved["border_size_explicit"])
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 3.0)

            # A later unrelated save keeps the explicit override.
            again = bar.load_config(path)
            again["auto_hide"] = False
            bar.save_config(again, path)
            saved = self.read_json(path)
            self.assertEqual(saved["border_size"], 3.0)
            self.assertTrue(saved["border_size_explicit"])

    def test_hand_edited_border_size_survives_unrelated_save(self):
        self.set_hyprctl(FakeHyprctl(border=3))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            self.write_json(path, {"border_size": 1})
            cfg = bar.load_config(path)
            cfg["auto_hide"] = True
            bar.save_config(cfg, path)
            self.assertEqual(self.read_json(path)["border_size"], 1)
            self.assertEqual(bar.load_config(path, resolve_hyprland=True)["border_size"], 1.0)


class TestBorderSizeGeometry(unittest.TestCase):
    def _cfg(self, **kw):
        cfg = dict(bar.DEFAULT_CONFIG)
        cfg.update(kw)
        return cfg

    def test_draw_rect_inset_scales_with_border_size(self):
        edges = {"left": True, "right": True, "top": True, "bottom": True}
        for b in (0.0, 1.0, 2.0, 3.0, 4.0, 8.0):
            cfg = self._cfg(border_size=b)
            x, y, w, h = bar.compute_pill_draw_rect(
                200, 44, edges, b, outer_ring=True, outer_ring_size=bar.outer_ring_width(cfg)
            )
            inset = 1.5 * b  # ring (b) + half the border (b / 2)
            self.assertAlmostEqual(x, inset, msg=b)
            self.assertAlmostEqual(y, inset, msg=b)
            self.assertAlmostEqual(w, 200 - 2 * inset, msg=b)
            self.assertAlmostEqual(h, 44 - 2 * inset, msg=b)
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)

    def test_content_margins_scale_with_border_size(self):
        prev = None
        for b in (0.0, 1.0, 2.0, 4.0, 8.0):
            # Top-left pill: left/top edges are screen-flush (fixed 4px), right/bottom bordered.
            m = bar.pill_content_margins("top", "left", self._cfg(border_size=b))
            self.assertEqual(m["end"], int(math.ceil(2 * b)) + 4, b)
            self.assertEqual(m["bottom"], int(math.ceil(2 * b)) + 4, b)
            self.assertEqual((m["start"], m["top"]), (4, 4), b)
            if prev is not None:
                self.assertGreaterEqual(m["end"], prev)
            prev = m["end"]
        # Bottom centre hosts workspace pills that draw their own frames: no margins.
        self.assertEqual(
            bar.pill_content_margins("bottom", "center", self._cfg(border_size=4.0)),
            {"start": 0, "end": 0, "top": 0, "bottom": 0},
        )

    def test_workspace_group_padding_scales_with_border_size(self):
        expected = {0.0: 4, 3.0: 10, 8.0: 20}
        for b, pad in expected.items():
            cfg = self._cfg(border_size=b)
            css = bar.build_bar_css({}, cfg)
            m = re.search(r"\.demiarch-ws-group \{\s*margin: 0;\s*padding: ([^;]+);", css)
            self.assertIsNotNone(m, b)
            self.assertEqual(m.group(1).strip(), f"{pad}px {pad}px 4px {pad}px", b)
            # Same bordered inset the edge pills use for their content margins.
            self.assertEqual(pad, bar.pill_content_margins("top", "left", cfg)["end"], b)
        # Without the outer ring only the border itself is reserved.
        css = bar.build_bar_css({}, self._cfg(border_size=8.0, outer_border_ring=False))
        self.assertIn("padding: 12px 12px 4px 12px;", css)
        # No cfg keeps the shipped border_size 3 padding.
        self.assertIn("padding: 10px 10px 4px 10px;", bar.build_bar_css({}))

    def test_reload_reapplies_content_margins(self):
        class Inner:
            def __init__(self):
                self.m = {}

            def set_margin_start(self, v):
                self.m["start"] = v

            def set_margin_end(self, v):
                self.m["end"] = v

            def set_margin_top(self, v):
                self.m["top"] = v

            def set_margin_bottom(self, v):
                self.m["bottom"] = v

        class Pill:
            edge, slot = "top", "right"

            def __init__(self):
                self.inner = Inner()

        pill = Pill()
        bar.apply_pill_content_margins(pill, self._cfg(border_size=3.0))
        self.assertEqual(pill.inner.m["start"], 10)
        bar.apply_pill_content_margins(pill, self._cfg(border_size=1.0))
        self.assertEqual(pill.inner.m, {"start": 6, "end": 4, "top": 4, "bottom": 6})
        bar.apply_pill_content_margins(pill, self._cfg(border_size=0.0))
        self.assertEqual(pill.inner.m["start"], 4)

    def test_reload_paths_refresh_pill_margins(self):
        from pathlib import Path

        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertEqual(src.count("self._refresh_pill_margins()"), 2)
        self.assertIn("win._pills = (left_pill, center_pill, right_pill)", src)



class TestTaskbarWorkspacePillChrome(unittest.TestCase):
    """Taskbar card planning counts workspace-pill chrome that follows border_size (#479)."""

    # border_size -> (workspace group padding, chrome per workspace pill)
    EXPECTED = {0.0: (4, 12.0), 3.0: (10, 24.0), 8.0: (20, 44.0)}

    def _cfg(self, **kw):
        cfg = dict(bar.DEFAULT_CONFIG)
        cfg.update(kw)
        return cfg

    def test_pill_chrome_derives_from_group_padding(self):
        for b, (pad, chrome) in self.EXPECTED.items():
            cfg = self._cfg(border_size=b)
            self.assertEqual(bar.workspace_group_padding(cfg), pad, b)
            self.assertEqual(bar.taskbar_ws_pill_chrome(cfg), chrome, b)
            self.assertEqual(chrome, 2 * bar.workspace_group_padding(cfg) + 4, b)
        # Without the outer ring only the border itself is reserved (padding 12 at 8).
        self.assertEqual(
            bar.taskbar_ws_pill_chrome(self._cfg(border_size=8.0, outer_border_ring=False)), 28.0
        )
        # Omitting cfg keeps the shipped border_size 3 chrome.
        self.assertEqual(bar.taskbar_ws_pill_chrome(), 24.0)
        self.assertEqual(bar.taskbar_ws_pill_chrome(None), bar.TASKBAR_WS_PILL_CHROME_PX)

    def test_taskbar_chrome_width_scales_with_border_size(self):
        counts = [3, 0, 1]
        # gaps between cards: (3 - 1) * 4 = 8; empty workspace button: 36.
        extra = 8 + 36 + 0
        for b, (_pad, chrome) in self.EXPECTED.items():
            cfg = self._cfg(border_size=b)
            self.assertEqual(bar.taskbar_chrome_width(counts, cfg=cfg), 3 * chrome + extra, b)
            self.assertEqual(bar.taskbar_chrome_width([0], cfg=cfg), chrome + 36, b)
            self.assertEqual(bar.taskbar_chrome_width([], cfg=cfg), 0, b)
        # cfg omitted (and border_size 3) match the previous fixed 24px chrome.
        self.assertEqual(bar.taskbar_chrome_width(counts), 3 * 24 + extra)
        self.assertEqual(
            bar.taskbar_chrome_width(counts, cfg=self._cfg(border_size=3.0)),
            bar.taskbar_chrome_width(counts),
        )

    def test_card_layout_accounts_for_border_size_chrome(self):
        # Squeezed but still labelled cards, so the chrome directly changes card budgets
        # (icon-only cards would instead sit at their fixed icon width).
        cards = [[(600, True)], [(600, True)], [(600, True)]]
        mon_w, left, right = 1920, 80, 520
        avail = bar.compute_taskbar_available_width(mon_w, left, right)

        def total(plan):
            return sum(b for row in plan for b, _io in row)

        plans = {}
        for b, (_pad, chrome) in self.EXPECTED.items():
            cfg = self._cfg(border_size=b)
            plan = bar.compute_taskbar_card_layout(cards, mon_w, left, right, cfg=cfg)
            plans[b] = plan
            gaps = 0.0  # one card per workspace pill: no gaps between cards
            self.assertAlmostEqual(total(plan), avail - (3 * chrome + gaps), places=3, msg=b)
        # Larger borders leave less room for cards; smaller borders leave more.
        self.assertLess(total(plans[8.0]), total(plans[3.0]))
        self.assertGreater(total(plans[0.0]), total(plans[3.0]))
        # Omitting cfg is unchanged from before and equals border_size 3.
        base = bar.compute_taskbar_card_layout(cards, mon_w, left, right)
        self.assertEqual(base, plans[3.0])
        self.assertEqual(bar.compute_taskbar_card_layout(cards, mon_w, left, right, cfg=None), base)

    def _load_methods(self):
        import textwrap
        import types

        src = Path(BAR_PY).read_text(encoding="utf-8")
        ns = dict(vars(bar))
        ns["GLib"] = types.SimpleNamespace(
            SOURCE_CONTINUE=True, SOURCE_REMOVE=False, idle_add=lambda *a, **k: 0
        )
        chunks = [
            ("        def _on_reload_signal(self):", "        def _on_updates_signal(self):"),
            ("        def _replan_taskbar_card_widths(self):", "        def _queue_redraw_all(self):"),
            ("        def _handle_hyprland_event(self, line):", "        def _fetch_status_modules_bg(self):"),
        ]
        for start, end in chunks:
            exec(textwrap.dedent(src[src.index(start) : src.index(end)]), ns)
        return ns

    def _fake_app(self, ns, border_after, dragging=False):
        import types

        calls = []
        app = types.SimpleNamespace()
        app.cfg = self._cfg(border_size=3.0)
        app.palette = {}
        app.hidden = False
        app.drag = types.SimpleNamespace(active=dragging, dragging=dragging)
        app._pending_ws_rebuild = False
        bots = [types.SimpleNamespace(name="a"), types.SimpleNamespace(name="b")]
        app.windows_by_monitor = types.SimpleNamespace(pairs=lambda: [(None, b) for b in bots])
        app.hypr = types.SimpleNamespace(
            workspace_count=5,
            apply_event=lambda line: bar.HyprlandState(workspace_count=5).apply_event(line),
        )
        app.load_calls = []

        def load_config(resolve_hyprland=False):
            app.load_calls.append(resolve_hyprland)
            return self._cfg(border_size=border_after)

        ns["load_config"] = load_config
        ns["load_palette"] = lambda: {}
        ns["load_workspace_count"] = lambda: 5
        ns["record_last_action"] = lambda *a, **k: None
        ns["compute_bar_visibility"] = lambda hidden, cfg: (True, True)
        app._apply_css = lambda: calls.append(("css", app.cfg["border_size"]))
        app._set_bar_window_visible = lambda *a: None
        app._rebuild_workspaces = lambda: calls.append(
            ("rebuild", app.cfg["border_size"], app.drag.dragging)
        )
        app._refresh_top_left = lambda: None
        app._refresh_pill_margins = lambda: calls.append(("margins", app.cfg["border_size"]))
        app._ensure_anim_timer = lambda: None
        app._queue_redraw_all = lambda: None
        app._sync_auto_hide_mode = lambda: None
        app._refresh_hyprland_snapshot = lambda: None

        def apply_widths(bot_w):
            calls.append(("widths", bot_w.name, app.cfg["border_size"]))

        app._apply_taskbar_card_widths = apply_widths
        app._replan_taskbar_card_widths = types.MethodType(ns["_replan_taskbar_card_widths"], app)
        app._on_reload_signal = types.MethodType(ns["_on_reload_signal"], app)
        app._handle_hyprland_event = types.MethodType(ns["_handle_hyprland_event"], app)
        return app, calls

    def test_configreloaded_replans_taskbar_card_widths(self):
        ns = self._load_methods()
        for b in (0.0, 8.0):
            app, calls = self._fake_app(ns, b)
            app._handle_hyprland_event("configreloaded>>")
            self.assertEqual(app.cfg["border_size"], b)
            self.assertEqual(app.load_calls, [True])
            widths = [c for c in calls if c[0] == "widths"]
            self.assertEqual(widths, [("widths", "a", b), ("widths", "b", b)], b)
            # Re-planned after the new CSS/margins are applied.
            self.assertLess(calls.index(("margins", b)), calls.index(widths[0]))

    def test_configreloaded_mid_drag_defers_replan(self):
        ns = self._load_methods()
        app, calls = self._fake_app(ns, 8.0, dragging=True)
        app._handle_hyprland_event("configreloaded>>")
        self.assertEqual([c for c in calls if c[0] == "widths"], [])
        self.assertTrue(app._pending_ws_rebuild)

    def test_unrelated_events_do_not_replan(self):
        ns = self._load_methods()
        app, calls = self._fake_app(ns, 8.0)
        app._handle_hyprland_event("workspace>>2")
        self.assertEqual([c for c in calls if c[0] == "widths"], [])

    def test_reload_signal_replans_taskbar_card_widths(self):
        ns = self._load_methods()
        for b in (0.0, 8.0):
            app, calls = self._fake_app(ns, b)
            app._on_reload_signal()
            self.assertEqual(app.cfg["border_size"], b)
            self.assertIn(("rebuild", b, False), calls)
            widths = [c for c in calls if c[0] == "widths"]
            self.assertEqual(widths, [("widths", "a", b), ("widths", "b", b)], b)

    def test_reload_signal_mid_drag_defers_replan(self):
        ns = self._load_methods()
        app, calls = self._fake_app(ns, 0.0, dragging=True)
        app._on_reload_signal()
        self.assertEqual([c for c in calls if c[0] == "widths"], [])
        self.assertTrue(app._pending_ws_rebuild)

    def test_card_width_planning_uses_current_cfg(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        start = src.index("        def _apply_taskbar_card_widths(self, bot_w):")
        end = src.index("        def _on_bottom_bar_width_changed(self, bot_w):")
        self.assertIn("cfg=getattr(self, \"cfg\", None),", src[start:end])


def _have_cairo():
    try:
        import cairo  # noqa: F401
    except ImportError:
        return False
    return True


@unittest.skipUnless(_have_cairo(), "pycairo is required for Cairo pixel checks")
class TestBorderSizePixels(unittest.TestCase):
    """Render a free-standing pill and measure the outer ring and gradient border bands."""

    SCALE = 8
    W, H = 160, 60

    def _cfg(self, **kw):
        cfg = dict(bar.DEFAULT_CONFIG)
        cfg.update({"edge_flush": False, "rounding": 0.0})
        cfg.update(kw)
        return cfg

    def _render(self, cfg):
        import cairo

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.W * self.SCALE, self.H * self.SCALE)
        cr = cairo.Context(surf)
        cr.scale(self.SCALE, self.SCALE)
        edges = {"left": True, "right": True, "top": True, "bottom": True}
        px, py, pw, ph = bar.compute_pill_draw_rect(
            self.W, self.H, edges, cfg["border_size"],
            outer_ring=cfg["outer_border_ring"], outer_ring_size=bar.outer_ring_width(cfg),
        )
        bar._draw_superellipse_pill(
            cr, px, py, pw, ph, (0.0, 0.0, 0.0, 0.0), edges, cfg, bar.DEFAULT_PALETTE, 45.0
        )
        surf.flush()
        return surf

    def _rgba(self, surf, lx, ly):
        x = int(math.floor(lx * self.SCALE))
        y = int(math.floor(ly * self.SCALE))
        if x < 0 or y < 0 or x >= surf.get_width() or y >= surf.get_height():
            return (0, 0, 0, 0)
        data = surf.get_data()
        i = y * surf.get_stride() + x * 4
        b, g, r, a = data[i], data[i + 1], data[i + 2], data[i + 3]
        if a:
            r, g, b = (min(255, round(c * 255 / a)) for c in (r, g, b))
        return (r, g, b, a)

    def _surface_rgb(self):
        surface = bar.hex_to_rgba(bar.DEFAULT_PALETTE["surface"])
        return tuple(round(c * 255) for c in surface[:3])

    def _is_surface(self, surf, lx, ly):
        r, g, b, a = self._rgba(surf, lx, ly)
        sr, sg, sb = self._surface_rgb()
        return a > 16 and abs(r - sr) <= 6 and abs(g - sg) <= 6 and abs(b - sb) <= 6

    def _scan_left_edge(self, surf):
        """Walk inward from the left edge at mid-height; return (ring_px, border_px, surface_x)."""
        y = self.H / 2.0
        step = 1.0 / self.SCALE
        x = 0.0
        ring = border = 0.0
        # Transparent margin before the ring.
        while x < self.W and self._rgba(surf, x, y)[3] < 16:
            x += step
        while x < self.W:
            r, g, b, a = self._rgba(surf, x, y)
            if a > 16 and max(r, g, b) < 40 and not self._is_surface(surf, x, y):
                ring += step
                x += step
            else:
                break
        while x < self.W and not self._is_surface(surf, x, y):
            border += step
            x += step
        return ring, border, x

    def test_border_bands_match_border_size(self):
        for b in (1.0, 2.0, 3.0, 4.0):
            surf = self._render(self._cfg(border_size=b))
            ring, border, _ = self._scan_left_edge(surf)
            tol = 2.0 / self.SCALE
            self.assertAlmostEqual(ring, b, delta=tol, msg=f"ring at border_size {b}")
            self.assertAlmostEqual(border, b, delta=tol, msg=f"border at border_size {b}")

    def test_zero_border_size_draws_no_border_or_ring(self):
        surf = self._render(self._cfg(border_size=0.0))
        ring, border, surface_x = self._scan_left_edge(surf)
        self.assertEqual(ring, 0.0)
        self.assertEqual(border, 0.0)
        # The surface starts at the widget edge: no stray hairline outside it.
        self.assertLess(surface_x, 1.0 / self.SCALE + 1e-9)
        # Nothing is painted outside the allocation and the interior is the surface colour.
        r, g, b, a = self._rgba(surf, self.W / 2.0, self.H / 2.0)
        self.assertGreater(a, 16)

    def test_large_border_size_keeps_surface_visible(self):
        surf = self._render(self._cfg(border_size=8.0))
        ring, border, surface_x = self._scan_left_edge(surf)
        tol = 2.0 / self.SCALE
        self.assertAlmostEqual(ring, 8.0, delta=tol)
        self.assertAlmostEqual(border, 8.0, delta=tol)
        self.assertLess(surface_x, self.W / 2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
