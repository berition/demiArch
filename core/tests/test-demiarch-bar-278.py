#!/usr/bin/env python3
"""Automated test suite for demiarch-bar (demiArch #278)."""
import datetime
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import selectors
import signal
import subprocess
import sys
import time
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
BAR_PY = os.path.join(REPO, "desktops", "shared", "hypr", "demiarch-bar.py")
BAR_SH = os.path.join(REPO, "desktops", "shared", "hypr", "bar.sh")


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()


class TestSpatialTaskbar(unittest.TestCase):
    def test_spatial_sort_left_to_right_then_top_to_bottom(self):
        clients = [
            {"address": "0x3", "at": [960, 540], "workspace": {"id": 1}, "class": "kitty", "mapped": True},
            {"address": "0x1", "at": [16, 60], "workspace": {"id": 1}, "class": "firefox", "mapped": True},
            {"address": "0x2", "at": [960, 60], "workspace": {"id": 1}, "class": "code", "mapped": True},
            {"address": "0x4", "at": [16, 540], "workspace": {"id": 1}, "class": "nautilus", "mapped": True},
        ]
        ordered = bar.sort_windows_spatially(clients)
        self.assertEqual([c["address"] for c in ordered], ["0x1", "0x4", "0x2", "0x3"])

    def test_group_clients_filters_ignored_and_unmapped(self):
        clients = [
            {"address": "0x1", "at": [200, 50], "workspace": {"id": 1}, "class": "brave", "mapped": True},
            {"address": "0x2", "at": [10, 50], "workspace": {"id": 1}, "class": "ghostty", "mapped": True},
            {"address": "0x3", "at": [0, 0], "workspace": {"id": 1}, "class": "rofi", "mapped": True},
            {"address": "0x4", "at": [0, 0], "workspace": {"id": 1}, "class": "wofi", "mapped": True},
            {"address": "0x5", "at": [0, 0], "workspace": {"id": 1}, "class": "ghostty", "mapped": False},
            {"address": "0x6", "at": [50, 50], "workspace": {"id": 3}, "class": "steam", "mapped": True},
        ]
        grouped = bar.group_clients_by_workspace(clients, workspace_count=5, spatial=True)
        self.assertEqual(list(grouped.keys()), [1, 2, 3, 4, 5])
        self.assertEqual([c["address"] for c in grouped[1]], ["0x2", "0x1"])
        self.assertEqual(grouped[2], [])
        self.assertEqual([c["address"] for c in grouped[3]], ["0x6"])

    def test_smooth_transitions_open_slide_close(self):
        tr = bar.TaskbarTransitionState(card_width=140.0, card_gap=4.0)
        tr.sync(["0x1", "0x2"])
        self.assertEqual(tr.cards["0x1"].width_factor, 0.0)
        for _ in range(40):
            tr.tick(0.05)
        self.assertEqual(tr.cards["0x1"].width_factor, 1.0)
        self.assertEqual(tr.cards["0x2"].display_x, 144.0)
        # Reorder slides smoothly toward new target_x
        tr.sync(["0x2", "0x1"])
        self.assertEqual(tr.cards["0x2"].target_x, 0.0)
        tr.tick(0.05)
        self.assertGreater(tr.cards["0x2"].display_x, 0.0)
        self.assertLess(tr.cards["0x2"].display_x, 144.0)
        # Closing fades out and prunes
        tr.sync(["0x2"])
        self.assertTrue(tr.cards["0x1"].closing)
        for _ in range(50):
            tr.tick(0.05)
        self.assertNotIn("0x1", tr.cards)


class TestChromeDragAndDrop(unittest.TestCase):
    def test_below_threshold_is_noop(self):
        dnd = bar.ChromeDragController()
        dnd.begin("0x1", 1, 100, 1050)
        dnd.update(103, 1051, {1: (0, 1036, 200, 44), 2: (210, 1036, 100, 44)}, {"0x1": (20, 1040, 100, 36)})
        action = dnd.finish([1, 2, 3, 4, 5])
        self.assertEqual(action.kind, "none")
        self.assertEqual(action.hyprctl_commands(), [])

    def test_drag_to_other_workspace_pill(self):
        dnd = bar.ChromeDragController()
        ws_rects = {1: (100, 1036, 160, 44), 2: (270, 1036, 120, 44)}
        card_rects = {"0xabc": (120, 1040, 120, 36)}
        dnd.begin("0xabc", 1, 150, 1055)
        dnd.update(310, 1055, ws_rects, card_rects)
        action = dnd.finish([1, 2, 3, 4, 5], silent=True)
        self.assertEqual(action.kind, "move_workspace")
        self.assertEqual(action.target_workspace, 2)
        self.assertEqual(
            action.hyprctl_commands(),
            [['hl.dsp.window.move({ window = "address:0xabc", workspace = 2, follow = false })']],
        )

    def test_drag_to_new_workspace_slot(self):
        dnd = bar.ChromeDragController()
        ws_rects = {1: (100, 1036, 160, 44)}
        card_rects = {"0xabc": (120, 1040, 120, 36)}
        new_slot = (500, 1036, 44, 44)
        dnd.begin("0xabc", 1, 150, 1055)
        dnd.update(520, 1055, ws_rects, card_rects, new_ws_rect=new_slot)
        action = dnd.finish([1, 2, 3, 4, 5], silent=False)
        self.assertEqual(action.kind, "new_workspace")
        self.assertEqual(action.target_workspace, 6)
        self.assertEqual(
            action.hyprctl_commands(),
            [['hl.dsp.window.move({ window = "address:0xabc", workspace = 6, follow = true })']],
        )

    def test_drag_reorder_swap_on_same_workspace(self):
        dnd = bar.ChromeDragController()
        ws_rects = {1: (100, 1036, 300, 44)}
        card_rects = {"0x1": (110, 1040, 100, 36), "0x2": (220, 1040, 100, 36)}
        dnd.begin("0x1", 1, 150, 1055)
        dnd.update(285, 1055, ws_rects, card_rects)
        action = dnd.finish([1, 2, 3, 4, 5])
        self.assertEqual(action.kind, "reorder")
        self.assertEqual(action.swap_with, "r")
        self.assertEqual(
            action.hyprctl_commands(),
            [
                ['hl.dsp.focus({ window = "address:0x1" })'],
                ['hl.dsp.window.swap({ direction = "r" })'],
            ],
        )


class TestHeldCardDragAnimation(unittest.TestCase):
    """Held taskbar card smooth drag tracking, clamping, drop settle, and cancel spring-back."""

    def test_threshold_gates_animator_activation(self):
        dnd = bar.ChromeDragController()
        anim = bar.HeldCardDragAnimator()
        ws_rects = {1: (100, 4, 240, 40), 2: (350, 4, 140, 40)}
        card_rects = {"0x1": (110, 12, 120, 28)}
        dnd.begin("0x1", 1, 160, 24)
        dnd.update(164, 24, ws_rects, card_rects)
        self.assertFalse(dnd.dragging)
        self.assertFalse(anim.is_active)

        dnd.update(175, 24, ws_rects, card_rects)
        self.assertTrue(dnd.dragging)
        anim.start_drag(
            "0x1", 1, card_rects["0x1"], 175, 24, 1920, 44,
            label="Browser", icon_class="brave-browser", active_window=True,
            press_x=dnd.start_x, press_y=dnd.start_y,
        )
        self.assertTrue(anim.is_active)
        self.assertEqual(anim.phase, "dragging")
        self.assertEqual(anim.address, "0x1")
        self.assertEqual(anim.source_workspace, 1)
        self.assertEqual(anim.label, "Browser")
        self.assertAlmostEqual(anim.grab_offset_x, 50.0)

    def test_bounds_clamping_keeps_card_inside_bar(self):
        cx, cy = bar.clamp_held_card_position(-200, -50, 140, 28, 1920, 44)
        self.assertEqual(cx, 4.0)
        self.assertEqual(cy, 2.0)

        cx2, cy2 = bar.clamp_held_card_position(2500, 120, 140, 28, 1920, 44)
        self.assertEqual(cx2, 1920.0 - 140.0 - 4.0)
        self.assertEqual(cy2, 44.0 - 28.0 - 2.0)

    def test_smooth_damped_tracking_and_lift(self):
        anim = bar.HeldCardDragAnimator()
        anim.start_drag(
            "0x1", 1, (200, 12, 140, 28), 260, 24, 1920, 44,
            label="Editor", press_x=260, press_y=24,
        )
        anim.update_pointer(560, 24, hover_workspace=2)
        self.assertEqual(anim.hover_workspace, 2)
        prev_x = anim.current_x
        prev_lift = anim.lift
        # First step moves partially (smooth, never an instant jump)
        self.assertTrue(anim.step(0.016))
        self.assertGreater(anim.current_x, prev_x)
        self.assertLess(anim.current_x, anim.target_x)
        self.assertGreater(anim.lift, prev_lift)
        self.assertLess(anim.lift, 1.0)
        # Converges smoothly over ~300ms
        for _ in range(25):
            anim.step(0.016)
        self.assertAlmostEqual(anim.current_x, anim.target_x, delta=1.5)
        self.assertGreater(anim.lift, 0.95)

    def test_drop_target_highlights_workspace_new_slot_and_reorder(self):
        dnd = bar.ChromeDragController()
        anim = bar.HeldCardDragAnimator()
        ws_rects = {1: (100, 4, 260, 40), 2: (370, 4, 140, 40)}
        card_rects = {"0x1": (110, 12, 110, 28), "0x2": (230, 12, 110, 28)}
        new_slot = (520, 0, 26, 44)
        dnd.begin("0x1", 1, 150, 24)
        dnd.update(410, 24, ws_rects, card_rects, new_slot)
        anim.start_drag("0x1", 1, card_rects["0x1"], 410, 24, 1920, 44, press_x=150, press_y=24)
        anim.update_pointer(410, 24, hover_workspace=dnd.hover_workspace)
        self.assertEqual(anim.hover_workspace, 2)
        self.assertFalse(anim.hover_new_workspace)
        self.assertIsNone(anim.insertion_x)

        dnd.update(530, 24, ws_rects, card_rects, new_slot)
        anim.update_pointer(530, 24, hover_new_workspace=dnd.hover_new_workspace)
        self.assertTrue(anim.hover_new_workspace)
        self.assertIsNone(anim.hover_workspace)

        dnd.update(310, 24, ws_rects, card_rects, new_slot)
        self.assertEqual(dnd.hover_swap_direction, "r")
        self.assertEqual(dnd.hover_swap_address, "0x2")
        anim.update_pointer(
            310, 24,
            hover_swap_direction=dnd.hover_swap_direction,
            insertion_rect=card_rects[dnd.hover_swap_address],
        )
        self.assertEqual(anim.hover_swap_direction, "r")
        self.assertEqual(anim.insertion_x, 340.0)

    def test_release_settle_completes_cleanly_and_preserves_lua_dispatch(self):
        dnd = bar.ChromeDragController()
        anim = bar.HeldCardDragAnimator()
        ws_rects = {1: (100, 4, 160, 40), 2: (270, 4, 140, 40)}
        card_rects = {"0xabc": (110, 12, 120, 28)}
        dnd.begin("0xabc", 1, 150, 24)
        dnd.update(330, 24, ws_rects, card_rects)
        anim.start_drag("0xabc", 1, card_rects["0xabc"], 330, 24, 1920, 44, press_x=150, press_y=24)
        for _ in range(10):
            anim.step(0.016)

        action = dnd.finish([1, 2, 3], silent=True)
        self.assertEqual(action.kind, "move_workspace")
        self.assertEqual(action.target_workspace, 2)
        self.assertEqual(
            action.hyprctl_commands(),
            [['hl.dsp.window.move({ window = "address:0xabc", workspace = 2, follow = false })']],
        )

        anim.begin_settle(ws_rects[2])
        self.assertEqual(anim.phase, "settling")
        for _ in range(40):
            if not anim.step(0.016):
                break
        self.assertFalse(anim.is_active)
        self.assertEqual(anim.phase, "idle")
        self.assertIsNone(anim.address)
        self.assertEqual(anim.lift, 0.0)

    def test_cancel_springs_back_to_origin_and_clears_state(self):
        dnd = bar.ChromeDragController()
        anim = bar.HeldCardDragAnimator()
        origin = (120.0, 12.0, 120.0, 28.0)
        dnd.begin("0x1", 1, 160, 24)
        dnd.update(520, 24, {1: (100, 4, 160, 40), 2: (480, 4, 140, 40)}, {"0x1": origin})
        anim.start_drag("0x1", 1, origin, 520, 24, 1920, 44, press_x=160, press_y=24)
        for _ in range(12):
            anim.step(0.016)
        self.assertGreater(anim.current_x, origin[0] + 150.0)

        dnd.cancel()
        anim.begin_cancel()
        self.assertEqual(anim.phase, "canceling")
        self.assertAlmostEqual(anim.target_x, origin[0])
        self.assertAlmostEqual(anim.target_y, origin[1])
        # Intermediate frame is moving back toward origin
        self.assertTrue(anim.step(0.016))
        self.assertGreater(anim.current_x, origin[0])
        # Finishes cleanly with zero stuck state
        for _ in range(45):
            if not anim.step(0.016):
                break
        self.assertFalse(anim.is_active)
        self.assertEqual(anim.phase, "idle")
        self.assertIsNone(anim.address)
        self.assertEqual(anim.lift, 0.0)
        self.assertEqual(anim.opacity, 0.0)


class TestHyprlandLuaDispatchers(unittest.TestCase):
    """Workspace clicks and drags must use Hyprland 0.57 hl.dsp.* Lua dispatchers."""

    LEGACY = ("workspace", "movetoworkspace", "movetoworkspacesilent", "focuswindow", "swapwindow")

    def test_workspace_click_focuses_workspace(self):
        self.assertEqual(bar.workspace_focus_expr(3), "hl.dsp.focus({ workspace = 3 })")
        self.assertEqual(
            bar.hyprctl_dispatch(bar.workspace_focus_expr(3), dry_run=True)["command"],
            ["hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })"],
        )

    def test_drag_commands_are_single_lua_dispatch_arguments(self):
        move = bar.DragAction("move_workspace", "0xabc", target_workspace=2, silent=True)
        follow = bar.DragAction("new_workspace", "0xabc", target_workspace=6, silent=False)
        reorder = bar.DragAction("reorder", "0x1", swap_with="l")
        for action in (move, follow, reorder):
            for cmd in action.hyprctl_commands():
                self.assertEqual(len(cmd), 1)
                self.assertTrue(cmd[0].startswith("hl.dsp."), cmd)
                self.assertNotIn(cmd[0], self.LEGACY)
                sent = bar.hyprctl_dispatch(cmd[0], dry_run=True)["command"]
                self.assertEqual(sent, ["hyprctl", "dispatch", cmd[0]])
        self.assertEqual(
            reorder.hyprctl_commands()[1],
            ['hl.dsp.window.swap({ direction = "l" })'],
        )

    def test_bar_source_has_no_legacy_dispatch_calls(self):
        src = Path(bar.__file__).read_text(encoding="utf-8")
        for legacy in self.LEGACY:
            self.assertNotIn(f'hyprctl_dispatch("{legacy}"', src)
            self.assertNotIn(f'["{legacy}"', src)


class TestAutoHide(unittest.TestCase):
    def test_default_auto_hide_off_keeps_exclusive_zone(self):
        cfg = bar.validate_config({})
        self.assertFalse(cfg["auto_hide"])
        self.assertNotIn("oled", cfg)
        self.assertEqual(bar.compute_bar_exclusive_zone(cfg), 44)

    def test_enabled_auto_hide_releases_exclusive_zone(self):
        cfg = bar.validate_config({"auto_hide": True})
        self.assertTrue(cfg["auto_hide"])
        self.assertEqual(bar.compute_bar_exclusive_zone(cfg), 0)

    def test_legacy_oled_enabled_migrates_to_auto_hide(self):
        on = bar.validate_config({"oled": {"enabled": True, "amplitude_px": 7}})
        self.assertTrue(on["auto_hide"])
        self.assertNotIn("oled", on)
        off = bar.validate_config({"oled": {"enabled": False}})
        self.assertFalse(off["auto_hide"])
        self.assertNotIn("oled", off)
        explicit = bar.validate_config({"auto_hide": False, "oled": {"enabled": True}})
        self.assertFalse(explicit["auto_hide"])
        self.assertNotIn("oled", explicit)

    def test_load_config_persists_oled_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"oled": {"enabled": True, "interval_sec": 60}}, fh)
            cfg = bar.load_config(path)
            self.assertTrue(cfg["auto_hide"])
            with open(path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertTrue(saved["auto_hide"])
            self.assertNotIn("oled", saved)

    def test_ease_out_slide_and_fade(self):
        self.assertEqual(bar.ease_out_cubic(0), 0.0)
        self.assertEqual(bar.ease_out_cubic(1), 1.0)
        self.assertGreater(bar.ease_out_cubic(0.5), 0.5)
        mid = bar.auto_hide_progress(0.0, 1.0, bar.AUTO_HIDE_ANIM_SEC / 2)
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 1.0)
        self.assertEqual(bar.auto_hide_progress(0.0, 1.0, bar.AUTO_HIDE_ANIM_SEC), 1.0)
        self.assertEqual(bar.auto_hide_layer_margin(0.0, 44), 0)
        self.assertEqual(bar.auto_hide_layer_margin(1.0, 44), -44)
        self.assertEqual(bar.auto_hide_opacity(0.0), 1.0)
        self.assertEqual(bar.auto_hide_opacity(1.0), 0.0)

    def test_idle_hide_reveal_holds_and_cancel(self):
        edge = bar.AutoHideEdge()
        now = 100.0
        edge.update(now, enabled=True)
        self.assertEqual(edge.progress, 0.0)
        edge.update(now + bar.AUTO_HIDE_IDLE_SEC - 0.05, enabled=True)
        self.assertEqual(edge.progress, 0.0)
        edge.update(now + bar.AUTO_HIDE_IDLE_SEC, enabled=True)
        edge.update(now + bar.AUTO_HIDE_IDLE_SEC + bar.AUTO_HIDE_ANIM_SEC, enabled=True)
        self.assertEqual(edge.progress, 1.0)
        self.assertTrue(edge.hidden)

        edge.set_pointer(True, "trigger")
        edge.update(now + 2.0, enabled=True)
        edge.update(now + 2.0 + bar.AUTO_HIDE_ANIM_SEC, enabled=True)
        self.assertEqual(edge.progress, 0.0)
        self.assertFalse(edge.hidden)

        edge.set_pointer(False, "trigger")
        edge.update(now + 3.0, enabled=True)
        edge.update(now + 3.0 + bar.AUTO_HIDE_IDLE_SEC, enabled=True)
        edge.update(now + 3.0 + bar.AUTO_HIDE_IDLE_SEC + 0.05, enabled=True)
        self.assertGreater(edge.progress, 0.0)
        self.assertLess(edge.progress, 1.0)
        edge.set_pointer(True, "bar")
        edge.update(now + 3.0 + bar.AUTO_HIDE_IDLE_SEC + 0.06, enabled=True)
        edge.update(now + 4.0, enabled=True)
        self.assertEqual(edge.progress, 0.0)

        edge.set_pointer(False, "bar")
        held = bar.AutoHideEdge()
        held.update(50.0, hold=True, enabled=True)
        held.update(50.0 + 5.0, hold=True, enabled=True)
        self.assertEqual(held.progress, 0.0)

        disabled = bar.AutoHideEdge()
        disabled.progress = 1.0
        disabled.update(1.0, enabled=False)
        self.assertEqual(disabled.progress, 0.0)

    def test_stay_revealed_reasons_and_panel_namespaces(self):
        self.assertFalse(bar.auto_hide_should_stay_revealed())
        self.assertTrue(bar.auto_hide_should_stay_revealed(pointer_inside=True))
        self.assertTrue(bar.auto_hide_should_stay_revealed(menu_open=True))
        self.assertTrue(bar.auto_hide_should_stay_revealed(drag_active=True))
        self.assertTrue(bar.auto_hide_should_stay_revealed(preview_visible=True))
        layers = {
            "DP-1": {
                "levels": {
                    "2": [{"namespace": "demiarch-calendar"}],
                    "0": [{"namespace": "demiarch-bar-bottom"}],
                }
            }
        }
        self.assertTrue(bar.bar_panel_is_open(layers))
        self.assertFalse(bar.bar_panel_is_open({"DP-1": {"levels": {"1": [{"namespace": "demiarch-bar-top"}]}}}))
        for ns in (
            "demiarch-menu",
            "demiarch-app-launcher",
            "demiarch-updater",
            "demiarch-bar-panel",
        ):
            self.assertTrue(bar.bar_panel_is_open([{"namespace": ns}]), ns)


class TestClockAndVisuals(unittest.TestCase):
    def test_ordinal_and_split_clock_cards(self):
        self.assertEqual(bar.ordinal_day(1), "1st")
        self.assertEqual(bar.ordinal_day(2), "2nd")
        self.assertEqual(bar.ordinal_day(3), "3rd")
        self.assertEqual(bar.ordinal_day(4), "4th")
        self.assertEqual(bar.ordinal_day(11), "11th")
        self.assertEqual(bar.ordinal_day(12), "12th")
        self.assertEqual(bar.ordinal_day(13), "13th")
        self.assertEqual(bar.ordinal_day(21), "21st")
        self.assertEqual(bar.ordinal_day(22), "22nd")
        self.assertEqual(bar.ordinal_day(23), "23rd")
        self.assertEqual(bar.ordinal_day(31), "31st")

        dt = datetime.datetime(2026, 12, 25, 14, 5, 9)
        date_s, time_s = bar.format_clock_cards(dt)
        self.assertEqual(date_s, "Friday, December 25th, 2026")
        self.assertEqual(time_s, "14:05:09")

    def test_superellipse_and_edge_flush_corners(self):
        r = bar.SUPER_ROUNDING
        g = bar.GROUPED_INNER_RADIUS
        self.assertEqual(bar.pill_corner_radii("top", "left", r, True), (0.0, 0.0, r, 0.0))
        self.assertEqual(bar.pill_corner_radii("top", "center", r, True, grouped=False), (0.0, 0.0, r, r))
        self.assertEqual(bar.pill_corner_radii("top", "center", r, True, grouped=True), (0.0, 0.0, g, g))
        self.assertEqual(bar.pill_corner_radii("top", "right", r, True), (0.0, 0.0, 0.0, r))
        self.assertEqual(bar.pill_corner_radii("bottom", "left", r, True), (0.0, r, 0.0, 0.0))
        self.assertEqual(bar.pill_corner_radii("bottom", "right", r, True), (r, 0.0, 0.0, 0.0))

        self.assertEqual(bar.pill_visible_edges("top", "left", True), {"top": False, "bottom": True, "left": False, "right": True})
        self.assertEqual(bar.pill_visible_edges("bottom", "center", True), {"top": True, "bottom": False, "left": True, "right": True})

        pts = bar.rounded_rect_points(0, 0, 200, 44, (0, 0, 7, 7), power=10.0)
        self.assertGreater(len(pts), 10)

        x0, y0, x1, y1 = bar.border_gradient_endpoints(200, 44, 45)
        self.assertNotEqual((x0, y0), (x1, y1))

    def test_matugen_css_loads_and_parses_in_gtk3(self):
        with tempfile.TemporaryDirectory() as tmp:
            css_path = os.path.join(tmp, "colors.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write("@define-color surface #101116;\n@define-color primary #aabbff;\n")
            pal = bar.load_palette(css_path)
            self.assertEqual(pal["surface"], "#101116")
            self.assertEqual(pal["primary"], "#aabbff")
            css = bar.build_bar_css(pal)
            self.assertIn("@define-color primary #aabbff;", css)
            try:
                import gi
                gi.require_version("Gtk", "3.0")
                from gi.repository import Gtk
                errors = []
                provider = Gtk.CssProvider()
                provider.connect("parsing-error", lambda _p, _s, e: errors.append(str(e)))
                provider.load_from_data(css.encode("utf-8"))
                self.assertEqual(errors, [])
            except Exception:
                pass


class TestHyprlandIpcAndMultiMonitor(unittest.TestCase):
    def test_events_and_monitor_tracking(self):
        st = bar.HyprlandState(workspace_count=5)
        st.apply_snapshot(
            monitors=[
                {"name": "DP-1", "focused": True, "activeWorkspace": {"id": 1}},
                {"name": "HDMI-A-1", "focused": False, "activeWorkspace": {"id": 2}},
            ]
        )
        self.assertEqual(st.focused_monitor, "DP-1")
        self.assertIn("workspaces", st.apply_event("workspacev2>>3,3"))
        self.assertEqual(st.active_workspace_by_monitor["DP-1"], 3)
        self.assertIn("title", st.apply_event("activewindow>>ghostty,bash — demiArch"))
        self.assertEqual(st.active_window_title, "bash — demiArch")
        self.assertIn("monitors", st.apply_event("monitoraddedv2>>2,DP-2,Dell"))
        self.assertIn("DP-2", st.monitors)
        self.assertIn("monitors", st.apply_event("monitorremovedv2>>2,DP-2,Dell"))
        self.assertNotIn("DP-2", st.monitors)
        self.assertIn("workspaces", st.apply_event("urgent>>deadbeef"))
        self.assertIn("0xdeadbeef", st.urgent_addresses)


class TestLowUsageCliAndBarSh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-bar-test-")
        self.env = os.environ.copy()
        self.env["XDG_CONFIG_HOME"] = os.path.join(self.tmp, "config")
        self.env["XDG_STATE_HOME"] = os.path.join(self.tmp, "state")
        self.env["XDG_RUNTIME_DIR"] = os.path.join(self.tmp, "run")
        os.makedirs(self.env["XDG_CONFIG_HOME"], exist_ok=True)
        os.makedirs(self.env["XDG_STATE_HOME"], exist_ok=True)
        os.makedirs(self.env["XDG_RUNTIME_DIR"], exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args, use_sh=False):
        cmd = ["bash", BAR_SH, *args] if use_sh else [sys.executable, BAR_PY, *args]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, check=False)

    def test_status_json_defaults_and_auto_hide_off(self):
        res = self.run_cli("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertFalse(data["running"])
        self.assertEqual(data["bar_height"], 44)
        self.assertFalse(data["auto_hide"])
        self.assertEqual(data["workspace_count"], 5)

    def test_set_dry_run_and_persist_and_last_log(self):
        dry = self.run_cli("set", "auto_hide", "true", "--dry-run", "--json")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(json.loads(dry.stdout)["dry_run"])
        self.assertFalse(os.path.exists(os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")))

        real = self.run_cli("auto-hide", "on", "--json")
        self.assertEqual(real.returncode, 0, real.stderr)
        payload = json.loads(real.stdout)
        self.assertTrue(payload["auto_hide"])

        last = self.run_cli("last")
        self.assertEqual(last.returncode, 0)
        self.assertIn("auto-hide on", last.stdout)

        # Invalid key fails cleanly
        bad = self.run_cli("set", "nonexistent.key", "1")
        self.assertNotEqual(bad.returncode, 0)

        # Reset restores defaults
        rst = self.run_cli("reset")
        self.assertEqual(rst.returncode, 0)
        st = json.loads(self.run_cli("status", "--json").stdout)
        self.assertFalse(st["auto_hide"])

    def test_geometry_api_query(self):
        reg = bar.TaskbarGeometryRegistry()
        reg.set_window_rect("0x1234", 420, 1036, 148, 36, monitor="DP-1", workspace=1)
        reg.set_workspace_rect(1, 400, 1036, 180, 44, monitor="DP-1")
        reg.save(os.path.join(self.env["XDG_RUNTIME_DIR"], "demiarch-bar", "geometry.json"))

        res = self.run_cli("geometry", "--address", "0x1234", "--json")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stdout)["x"], 420)

        miss = self.run_cli("geometry", "--address", "0xdead", "--json")
        self.assertEqual(miss.returncode, 1)

    def test_bar_sh_delegates_cli(self):
        res = self.run_cli("status", "--json", use_sh=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["bar_height"], 44)
        self.assertFalse(data["auto_hide"])



    def test_auto_hide_cli_status_on_off_and_dry_run(self):
        status = self.run_cli("auto-hide", "status", use_sh=True)
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(status.stdout.strip(), "auto-hide: off")

        dry = self.run_cli("auto-hide", "on", "--dry-run", "--json", use_sh=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        payload = json.loads(dry.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertTrue(payload["auto_hide"])
        cfg_path = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")
        self.assertFalse(os.path.exists(cfg_path))

        on = self.run_cli("auto-hide", "on", use_sh=True)
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertIn("auto-hide: on", on.stdout)
        saved = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        self.assertTrue(saved["auto_hide"])
        self.assertNotIn("oled", saved)

        off = self.run_cli("auto-hide", "off", "--json")
        self.assertEqual(off.returncode, 0, off.stderr)
        self.assertFalse(json.loads(off.stdout)["auto_hide"])

        legacy = self.run_cli("oled", "on")
        self.assertNotEqual(legacy.returncode, 0)

    def test_cli_migrates_legacy_oled_config(self):
        cfg_dir = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch")
        os.makedirs(cfg_dir, exist_ok=True)
        cfg_path = os.path.join(cfg_dir, "bar.json")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"oled": {"enabled": True, "amplitude_px": 7}}, fh)
        res = self.run_cli("get", "auto_hide", use_sh=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "True")
        saved = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        self.assertTrue(saved["auto_hide"])
        self.assertNotIn("oled", saved)

        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"oled": {"enabled": False}}, fh)
        res = self.run_cli("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(json.loads(res.stdout)["auto_hide"])
        saved = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        self.assertFalse(saved["auto_hide"])
        self.assertNotIn("oled", saved)


class TestAuditFixes292(unittest.TestCase):
    def test_set_config_key_allows_zero_and_one_for_numeric_fields(self):
        cfg = bar.validate_config({})
        cfg2 = bar.set_config_key(cfg, "border_size", "0")
        self.assertEqual(cfg2["border_size"], 0.0)
        cfg3 = bar.set_config_key(cfg2, "border_size", "1")
        self.assertEqual(cfg3["border_size"], 1.0)
        cfg5b = bar.set_config_key(cfg3, "rounding", "0")
        self.assertEqual(cfg5b["rounding"], 0.0)
        cfg6 = bar.set_config_key(cfg3, "auto_hide", "1")
        self.assertTrue(cfg6["auto_hide"])
        cfg7 = bar.set_config_key(cfg6, "auto_hide", "0")
        self.assertFalse(cfg7["auto_hide"])
        with self.assertRaises(ValueError):
            bar.set_config_key(cfg, "auto_hide", "maybe")

    def test_group_clients_preserves_special_minimized_windows(self):
        clients = [
            {
                "address": "0x10",
                "at": [100, 100],
                "workspace": {"id": -98, "name": "special:minimized"},
                "class": "firefox",
                "mapped": True,
                "tags": [],
            },
            {
                "address": "0x20",
                "at": [50, 100],
                "workspace": {"id": -98, "name": "special:minimized"},
                "class": "kitty",
                "mapped": True,
                "tags": [],
            },
            {
                "address": "0x30",
                "at": [10, 10],
                "workspace": {"id": -99, "name": "special:scratchpad"},
                "class": "ghostty",
                "mapped": True,
                "tags": [],
            },
            {
                "address": "0x40",
                "at": [200, 100],
                "workspace": {"id": 2, "name": "2"},
                "class": "code",
                "mapped": True,
                "tags": [],
            },
        ]
        grouped = bar.group_clients_by_workspace(
            clients,
            workspace_count=5,
            spatial=True,
            remembered_workspaces={"0x10": 2},
            default_minimized_workspace=1,
        )
        self.assertEqual([c["address"] for c in grouped[2]], ["0x10", "0x40"])
        self.assertEqual([c["address"] for c in grouped[1]], ["0x20"])
        all_addrs = [c["address"] for ws in grouped.values() for c in ws]
        self.assertNotIn("0x30", all_addrs)

    def test_read_minimized_origins(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig_file = os.path.join(tmp, "minimized-origins")
            with open(orig_file, "w", encoding="utf-8") as fh:
                fh.write("0xabc\t3\n0xdef\t1\ninvalid line\n")
            parsed = bar.read_minimized_origins(orig_file)
            self.assertEqual(parsed, {"0xabc": 3, "0xdef": 1})

    def test_bar_hide_no_double_toggle_and_visibility_flags(self):
        with open(BAR_SH, "r", encoding="utf-8") as fh:
            sh_text = fh.read()
        self.assertNotIn("sleep 1\n      flip", sh_text)
        self.assertNotIn("sleep 1\n    flip", sh_text)
        self.assertEqual(bar.compute_bar_visibility(True, {"show_top": True, "show_bottom": True}), (False, False))
        self.assertEqual(bar.compute_bar_visibility(False, {"show_top": True, "show_bottom": False}), (True, False))
        self.assertEqual(bar.compute_bar_visibility(False, {"show_top": False, "show_bottom": True}), (False, True))
        self.assertEqual(bar.compute_bar_visibility(False, {"show_top": False, "show_bottom": False}), (False, False))

    def test_cairo_pill_inset_bounds_prevent_clipping(self):
        edges = bar.pill_visible_edges("top", "left", edge_flush=True)
        px, py, pw, ph = bar.compute_pill_draw_rect(
            200.0, 44.0, edges, border_w=3.0, outer_ring=True
        )
        # Flush top & left edges have 0 inset; visible right & bottom edges inset by 3.0 + 1.5 = 4.5
        self.assertEqual(px, 0.0)
        self.assertEqual(py, 0.0)
        self.assertAlmostEqual(pw, 195.5)
        self.assertAlmostEqual(ph, 39.5)
        # Outer ring outermost edge on visible sides stays exactly within [0, alloc]
        outer_reach = 3.0 / 2.0 + 3.0
        self.assertLessEqual(px + pw + outer_reach, 200.0 + 1e-9)
        self.assertLessEqual(py + ph + outer_reach, 44.0 + 1e-9)

        all_vis = bar.pill_visible_edges("bottom", "center", edge_flush=False)
        px2, py2, pw2, ph2 = bar.compute_pill_draw_rect(
            300.0, 44.0, all_vis, border_w=3.0, outer_ring=True
        )
        self.assertGreaterEqual(px2 - outer_reach, 0.0)
        self.assertGreaterEqual(py2 - outer_reach, 0.0)
        self.assertLessEqual(px2 + pw2 + outer_reach, 300.0)
        self.assertLessEqual(py2 + ph2 + outer_reach, 44.0)

    def test_realtime_signal_bridge_handles_sigrtmin(self):
        hits = []
        bridge = bar.RealtimeSignalBridge()
        try:
            bridge.register(bar.SIG_UPDATES, lambda: hits.append("updates"))
            bridge.register(bar.SIG_MODE, lambda: hits.append("mode"))
            bridge.register(bar.SIG_APPMENU, lambda: hits.append("appmenu"))
            os.kill(os.getpid(), bar.SIG_UPDATES)
            os.kill(os.getpid(), bar.SIG_APPMENU)
            ran = bridge.drain()
            self.assertEqual(ran, 2)
            self.assertEqual(hits, ["updates", "appmenu"])
        finally:
            bridge.close()

    def test_compute_input_rects_unions_only_visible_pills(self):
        rects = bar.compute_input_rects(
            [
                (True, 0, 0, 220, 44),
                (False, 500, 0, 300, 44),
                (True, 1700, 0, 220, 44),
                (True, 100, 0, 0, 44),
            ],
            extra_rects=[(400, 10, 120, 30)],
        )
        self.assertEqual(rects, [(0, 0, 220, 44), (1700, 0, 220, 44), (400, 10, 120, 30)])

    def test_sni_item_parsing_pixmap_and_watcher_state(self):
        self.assertEqual(bar.parse_sni_item_id(":1.42/StatusNotifierItem"), (":1.42", "/StatusNotifierItem"))
        self.assertEqual(bar.parse_sni_item_id("/org/ayatana/item", sender=":1.99"), (":1.99", "/org/ayatana/item"))
        self.assertEqual(bar.parse_sni_item_id("org.kde.StatusNotifierItem-123-1"), ("org.kde.StatusNotifierItem-123-1", "/StatusNotifierItem"))

        # ARGB32 (A=0x80, R=0x11, G=0x22, B=0x33) -> RGBA (R=0x11, G=0x22, B=0x33, A=0x80)
        rgba = bar.sni_pixmap_to_rgba(1, 1, bytes([0x80, 0x11, 0x22, 0x33]))
        self.assertEqual(rgba, bytes([0x11, 0x22, 0x33, 0x80]))

        watcher = bar.SniWatcherState()
        watcher.register_host("org.kde.StatusNotifierHost-1")
        e1 = watcher.register_item("/StatusNotifierItem", sender=":1.50")
        self.assertIsNotNone(e1)
        self.assertEqual(watcher.registered_item_ids, [":1.50/StatusNotifierItem"])
        # Duplicate registration is ignored
        self.assertIsNone(watcher.register_item("/StatusNotifierItem", sender=":1.50"))
        # Owner exit removes item cleanly
        removed = watcher.remove_by_owner(":1.50")
        self.assertEqual(len(removed), 1)
        self.assertEqual(watcher.registered_item_ids, [])

    def test_swaync_line_parsing(self):
        unread = bar.parse_swaync_line('{"text":"3","alt":"notification","tooltip":"3 notifications","class":"notification"}')
        self.assertEqual(unread["icon"], "󰂚")
        self.assertEqual(unread["label"], "󰂚 3")
        self.assertEqual(unread["count"], 3)
        self.assertFalse(unread["dnd"])

        dnd = bar.parse_swaync_line('{"text":"0","alt":"dnd-none","tooltip":"DND","class":"dnd-none"}')
        self.assertEqual(dnd["icon"], "󰂛")
        self.assertEqual(dnd["label"], "󰂛")
        self.assertTrue(dnd["dnd"])

        empty = bar.parse_swaync_line("not-json")
        self.assertEqual(empty["icon"], "󰂜")
        self.assertEqual(empty["count"], 0)

    def test_monitor_window_registry_retains_and_destroys_without_leaking(self):
        class FakeMon:
            pass

        class FakeWin:
            def __init__(self):
                self.destroyed = False

            def destroy(self):
                self.destroyed = True

        reg = bar.MonitorWindowRegistry()
        mon = FakeMon()
        top_w, bot_w = FakeWin(), FakeWin()
        self.assertTrue(reg.attach(mon, top_w, bot_w))
        self.assertFalse(reg.attach(mon, top_w, bot_w))
        self.assertEqual(len(reg), 1)
        self.assertTrue(reg.contains(mon))
        reg.detach(mon)
        self.assertEqual(len(reg), 0)
        self.assertTrue(top_w.destroyed)
        self.assertTrue(bot_w.destroyed)

    def test_runtime_wiring_parity_and_thread_safety(self):
        with open(BAR_PY, "r", encoding="utf-8") as fh:
            py_text = fh.read()
        # No GLib.unix_signal_add on SIGRTMIN signals
        self.assertNotIn("GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_UPDATES", py_text)
        self.assertNotIn("GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_MODE", py_text)
        self.assertNotIn("GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_APPMENU", py_text)
        # Click-through input shape, Waybar click parity, mark.svg, SNI, SwayNC, GTK-thread socket dispatch
        self.assertIn("input_shape_combine_region", py_text)
        self.assertIn('"updates.sh"', py_text)
        self.assertIn('"menu"', py_text)
        self.assertIn('"--anchor"', py_text)
        self.assertIn('"southeast"', py_text)
        self.assertIn('"wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"', py_text)
        self.assertIn('"swaync-client", "-d", "-sw"', py_text)
        self.assertIn('"swaync-client", "-swb"', py_text)
        self.assertIn("resolve_mark_svg_path", py_text)
        self.assertIn("com.canonical.dbusmenu", py_text)
        self.assertIn("GLib.idle_add(self._handle_hyprland_event, line)", py_text)
        self.assertIn("if self.hidden:\n                return GLib.SOURCE_CONTINUE", py_text)


class TestPillFrameLook(unittest.TestCase):
    def test_outer_ring_matches_border_size_and_plugin_color(self):
        self.assertEqual(bar.BORDERS_PLUS_PLUS_SIZE, 3.0)
        self.assertEqual(bar.BORDERS_PLUS_PLUS_SIZE, bar.BORDER_SIZE)
        self.assertEqual(bar.outer_ring_width({}), 3.0)
        self.assertEqual(bar.outer_ring_width({"border_size": 2.0}), 2.0)
        self.assertEqual(bar.OUTER_RING_COLOR, (0.0, 0.0, 0.0, 0.933))
        self.assertEqual(round(0.933 * 255), 0xEE)
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("cr.set_source_rgba(*OUTER_RING_COLOR)", src)
        self.assertNotIn('palette.get("muted", DEFAULT_PALETTE["muted"]), 0.45', src)

    def test_visible_edges_reserve_full_ring_and_border(self):
        edges = bar.pill_visible_edges("top", "right", edge_flush=True)
        px, py, pw, ph = bar.compute_pill_draw_rect(200.0, 44.0, edges, border_w=3.0, outer_ring=True)
        # Visible left & bottom edges reserve the 3px ring plus the outer half of the 3px border.
        self.assertAlmostEqual(px, 4.5)
        self.assertEqual(py, 0.0)
        self.assertGreaterEqual(px - (3.0 + 3.0 / 2.0), 0.0)
        self.assertAlmostEqual(py + ph + 3.0 + 3.0 / 2.0, 44.0)
        # A configured border_size of 2 makes the ring 2px too: inset 2 + 1 = 3.
        ring = bar.outer_ring_width({"border_size": 2.0})
        px3, _, _, _ = bar.compute_pill_draw_rect(
            200.0, 44.0, edges, border_w=2.0, outer_ring=True, outer_ring_size=ring
        )
        self.assertAlmostEqual(px3, 3.0)
        # Without the ring only the outer half of the border is reserved.
        px4, _, _, _ = bar.compute_pill_draw_rect(200.0, 44.0, edges, border_w=3.0, outer_ring=False)
        self.assertAlmostEqual(px4, 1.5)

    def test_concentric_outer_radii_and_grouped_corners(self):
        # Defaults match visuals.lua rounding = 7 and rounding_power = 10; Hyprland renders that
        # exponent on a radius scaled by rounding_power / 2 (#406).
        self.assertEqual(bar.SUPER_ROUNDING, 7.0)
        self.assertEqual(bar.SUPER_ROUNDING_POWER, 10.0)
        self.assertEqual(bar.GROUPED_INNER_RADIUS, 3.5)
        self.assertEqual(bar.INNER_CARD_BIG_RADIUS, 3)
        self.assertEqual(bar.INNER_CARD_GROUPED_RADIUS, 2)
        self.assertEqual(bar.INNER_CARD_WS_GROUPED_RADIUS, 2)
        # Inner surface radius (7.0) minus 4px dark gap == concentric inner card big radius (3px).
        self.assertAlmostEqual(bar.SUPER_ROUNDING - bar.INNER_CARD_GAP, bar.INNER_CARD_BIG_RADIUS)
        self.assertGreater(bar.SUPER_ROUNDING, bar.GROUPED_INNER_RADIUS)
        # Concentric gradient border centerline (+1.5 -> 8.5, outer 10.0) and outer ring
        # centerline (+3.0 -> 11.5, outer 13.0) match Hyprland border_size=3 + borders-plus-plus.
        border_radii = bar.concentric_outer_radii((0.0, 0.0, 7.0, 0.0), 1.5)
        self.assertEqual(border_radii, (0.0, 0.0, 8.5, 0.0))
        ring_offset = 3.0 / 2.0 + 3.0 / 2.0
        self.assertEqual(
            bar.concentric_outer_radii(border_radii, ring_offset), (0.0, 0.0, 11.5, 0.0)
        )
        self.assertEqual(
            bar.concentric_outer_radii((7.0, 3.5, 0.0, 0.0), ring_offset), (10.0, 6.5, 0.0, 0.0)
        )
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("concentric_outer_radii(radii, radius_grow)", src)
        self.assertIn("grouped=False,", src)

    def test_hyprland_rounding_parsing_live_override_and_superellipse_geometry(self):
        # Parse visuals.lua directly from repo
        visuals = os.path.join(os.path.dirname(BAR_PY), "visuals.lua")
        self.assertEqual(bar.parse_visuals_lua_rounding(visuals), (7.0, 10.0))

        # Parse custom visuals.lua
        with tempfile.TemporaryDirectory() as tmp:
            custom = os.path.join(tmp, "visuals.lua")
            with open(custom, "w", encoding="utf-8") as fh:
                fh.write("hl.config({ decoration = {\n  rounding = 12,\n  rounding_power = 6.5,\n}\n})\n")
            self.assertEqual(bar.parse_visuals_lua_rounding(custom), (12.0, 6.5))

            # read_hyprland_rounding prefers live decoration:rounding and decoration:rounding_power
            # from hyprctl, falling back to visuals.lua (#406).
            orig_hyprctl = bar.hyprctl_json
            try:
                bar.hyprctl_json = lambda args, timeout=2.0: (
                    {"option": "decoration:rounding", "int": 9, "set": True}
                    if args == ["getoption", "decoration:rounding"]
                    else {"option": "decoration:rounding_power", "float": 10.0, "set": True}
                )
                self.assertEqual(bar.read_hyprland_rounding(custom), (9.0, 10.0))
                cfg_live = bar.load_config(os.path.join(tmp, "missing.json"), resolve_hyprland=True, visuals_path=custom)
                self.assertEqual(cfg_live["rounding"], 9.0)
                self.assertEqual(cfg_live["rounding_power"], 10.0)

                # Explicit bar.json overrides (rounding and rounding_power) still win
                cfg_path = os.path.join(tmp, "bar.json")
                with open(cfg_path, "w", encoding="utf-8") as fh:
                    json.dump({"rounding": 4.0, "rounding_power": 3.0}, fh)
                cfg_ov = bar.load_config(cfg_path, resolve_hyprland=True, visuals_path=custom)
                self.assertEqual(cfg_ov["rounding"], 4.0)
                self.assertEqual(cfg_ov["rounding_power"], 3.0)

                # Fallback when hyprctl is unavailable
                bar.hyprctl_json = lambda args, timeout=2.0: None
                self.assertEqual(bar.read_hyprland_rounding(custom), (12.0, 6.5))
            finally:
                bar.hyprctl_json = orig_hyprctl

        # Concentric inner card radii scale with rounding (including 0 -> 0)
        self.assertEqual(bar.concentric_inner_card_radii(0.0), (0, 0, 0))
        self.assertEqual(bar.concentric_inner_card_radii(7.0), (3, 2, 2))
        self.assertEqual(bar.concentric_inner_card_radii(12.0), (8, 5, 5))
        css_zero = bar.build_bar_css(bar.DEFAULT_PALETTE, {"rounding": 0.0})
        self.assertIn("border-radius: 0 0px 0 0;", css_zero)

        # Hyprland configreloaded event triggers config dirty flag
        st = bar.HyprlandState()
        self.assertIn("config", st.apply_event("configreloaded>>"))

        # Hyprland's exponent p=10 on its scaled radius 7 * 10 / 2 = 35 keeps the corner visibly
        # indented (~2.3px on the diagonal), unlike p=10 on the unscaled 7px radius (~0.47px).
        self.assertAlmostEqual(bar.hyprland_corner_radius(7.0, 10.0), 35.0)
        self.assertAlmostEqual(bar.hyprland_corner_radius(7.0, 2.0), 7.0)
        self.assertEqual(bar.hyprland_corner_radius(0.0, 10.0), 0.0)
        scaled = bar.hyprland_corner_radius(7.0, bar.SUPER_ROUNDING_POWER)
        pts_scaled = bar.superellipse_corner_points(0.0, 0.0, scaled, bar.SUPER_ROUNDING_POWER, 0, segments=24)
        pts_unscaled = bar.superellipse_corner_points(0.0, 0.0, 7.0, 10.0, 0, segments=24)
        for px, py in pts_scaled:
            lhs = abs(px / scaled) ** 10.0 + abs(py / scaled) ** 10.0
            self.assertAlmostEqual(lhs, 1.0, places=6)
        mid_scaled = pts_scaled[len(pts_scaled) // 2]
        mid_unscaled = pts_unscaled[len(pts_unscaled) // 2]
        self.assertAlmostEqual(abs(mid_scaled[0]), scaled * 2.0 ** (-0.1), places=6)
        self.assertGreater(scaled - abs(mid_scaled[0]), 2.0)
        self.assertLess(7.0 - abs(mid_unscaled[0]), 0.5)

    def test_workspace_pill_corner_radii(self):
        r = bar.SUPER_ROUNDING
        g = bar.GROUPED_INNER_RADIUS
        # Row of three: ends big (11.5), grouped neighbours small (5.5), bottom square.
        self.assertEqual(bar.workspace_pill_corner_radii(0, 3), (r, g, 0.0, 0.0))
        self.assertEqual(bar.workspace_pill_corner_radii(1, 3), (g, g, 0.0, 0.0))
        self.assertEqual(bar.workspace_pill_corner_radii(2, 3), (g, r, 0.0, 0.0))
        # Active pill is lifted, so both top corners use the big radius wherever it sits.
        self.assertEqual(bar.workspace_pill_corner_radii(1, 3, active=True), (r, r, 0.0, 0.0))
        self.assertEqual(bar.workspace_pill_corner_radii(0, 1), (r, r, 0.0, 0.0))

    def test_on_primary_on_tertiary_loading_and_fallbacks(self):
        self.assertEqual(bar.DEFAULT_PALETTE["on_primary"], "#292a60")
        self.assertEqual(bar.DEFAULT_PALETTE["on_tertiary"], "#46263a")
        missing = os.path.join(tempfile.gettempdir(), "demiarch-bar-no-such-colors.css")
        pal = bar.load_palette(missing)
        self.assertEqual(pal["on_primary"], "#292a60")
        self.assertEqual(pal["on_tertiary"], "#46263a")
        with tempfile.TemporaryDirectory() as tmp:
            css_path = os.path.join(tmp, "colors.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write("@define-color on_primary #112233;\n@define-color on_tertiary #445566;\n")
            pal = bar.load_palette(css_path)
        self.assertEqual(pal["on_primary"], "#112233")
        self.assertEqual(pal["on_tertiary"], "#445566")

    def test_active_vs_inactive_pill_border_gradient(self):
        pal = dict(bar.DEFAULT_PALETTE)
        self.assertEqual(bar.pill_border_gradient_colors(pal, active=False), ("#292a60", "#46263a"))
        self.assertEqual(bar.pill_border_gradient_colors(pal, active=True), ("#c1c1ff", "#e9b9d3"))
        pal.update({"on_primary": "#010203", "primary": "#aabbcc"})
        self.assertEqual(bar.pill_border_gradient_colors(pal, active=False)[0], "#010203")
        self.assertEqual(bar.pill_border_gradient_colors(pal, active=True)[0], "#aabbcc")
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        # Only the active workspace pill asks for the active gradient.
        self.assertIn("active=self.active,", src)
        self.assertIn("active=(ws_id == active_ws)", src)
        self.assertIn('if self.edge == "bottom" and self.slot == "center":', src)

    def test_tray_popup_menu_is_retained(self):
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("self._active_menu = menu", src)




class TestAuditFixesVisualAndFunctional(unittest.TestCase):
    def test_css_visual_fixes_clock_apps_typography_tooltips_and_min_height(self):
        css = bar.build_bar_css(bar.DEFAULT_PALETTE)
        # @on_primary and @on_tertiary exported
        self.assertIn("@define-color on_primary", css)
        self.assertIn("@define-color on_tertiary", css)
        # Waybar-matched typography & GTK3 min-height reset
        self.assertIn("font-style: italic;", css)
        self.assertIn("font-size: 14px;", css)
        self.assertIn("min-height: 0;", css)
        # Dark matugen tooltips
        self.assertIn("tooltip {", css)
        self.assertIn("background-color: @container;", css)
        # Clock/date cards suppress Adwaita white button chrome
        self.assertIn(".demiarch-clock-date,\n.demiarch-clock-time {", css)
        self.assertIn("background-image: none;", css)
        self.assertIn("box-shadow: none;", css)
        # Apps button: 51px wide, 0 padding, concentric top-right 3px radius (rounding 7 - 4px gap)
        self.assertIn("min-width: 51px;", css)
        self.assertIn("border-radius: 0 3px 0 0;", css)
        # Waybar parity: pastel gradient inner cards, dimmed inactive taskbar, active underline, transparent tray, dark menus
        self.assertIn(".demiarch-grad-card {", css)
        self.assertIn("linear-gradient(45deg, @primary, @tertiary)", css)
        self.assertIn("linear-gradient(alpha(@surface, 0.4), alpha(@surface, 0.4))", css)
        self.assertIn("box-shadow: inset 0 -2px @surface;", css)
        self.assertIn(".demiarch-tray-box,", css)
        self.assertIn(".context-menu {", css)
        self.assertIn("border-radius: 0 0 2px 3px;", css)
        self.assertIn("border-radius: 0 0 3px 2px;", css)
        self.assertIn("border-radius: 0 0 0 3px;", css)

    def test_pill_base_margins_clear_border_ring_and_keep_workspace_pills_flush(self):
        top_left = bar.compute_pill_base_margins("top", "left", edge_flush=True, border_w=3.0, outer_ring=True)
        # Visible bottom & right sides clear 3px ring + 3px border + 4px dark gap = 10px; screen-edge sides keep 4px dark gap
        self.assertEqual(top_left["bottom"], 10)
        self.assertEqual(top_left["end"], 10)
        self.assertEqual(top_left["top"], 4)
        self.assertEqual(top_left["start"], 4)

        bot_right = bar.compute_pill_base_margins("bottom", "right", edge_flush=True, border_w=3.0, outer_ring=True)
        self.assertEqual(bot_right["top"], 10)
        self.assertEqual(bot_right["start"], 10)
        self.assertEqual(bot_right["bottom"], 4)
        self.assertEqual(bot_right["end"], 4)

        # Bottom-center container has 0 margins so WorkspacePills sit flush on bottom screen edge
        bot_center = bar.compute_pill_base_margins("bottom", "center", edge_flush=True, border_w=3.0, outer_ring=True)
        self.assertEqual(bot_center, {"start": 0, "end": 0, "top": 0, "bottom": 0})

    def test_taskbar_available_width_clears_wider_side_pill(self):
        # Centred group: the wider side pill is reserved on both sides, plus 12px gaps.
        self.assertEqual(bar.compute_taskbar_available_width(1920, 80, 520), 1920 - 2 * 532)
        self.assertEqual(bar.compute_taskbar_available_width(1920, 600, 520), 1920 - 2 * 612)
        # Unmeasured side pills fall back to conservative estimates.
        self.assertEqual(
            bar.compute_taskbar_available_width(1920, 0, 0),
            1920 - 2 * (bar.TASKBAR_FALLBACK_RIGHT_PX + bar.TASKBAR_SIDE_GAP_PX),
        )
        # Narrow monitors never go negative.
        self.assertEqual(bar.compute_taskbar_available_width(640, 80, 520), 0)

    def test_taskbar_chrome_counts_empty_workspaces_and_card_gaps(self):
        self.assertEqual(bar.taskbar_chrome_width([]), 0)
        self.assertEqual(bar.taskbar_chrome_width([0]), 24 + 36)
        self.assertEqual(bar.taskbar_chrome_width([1]), 24)
        self.assertEqual(bar.taskbar_chrome_width([3, 0]), 24 + 8 + 24 + 36)

    def test_taskbar_card_widths_keep_natural_width_when_space_remains(self):
        self.assertEqual(bar.distribute_taskbar_card_widths([], 500), [])
        self.assertEqual(bar.distribute_taskbar_card_widths([300, 80], 500), [300, 80])
        self.assertEqual(bar.distribute_taskbar_card_widths([300], 300), [300])

    def test_taskbar_card_widths_water_fill_shares_unused_space(self):
        # Short card keeps its 60px; the two long cards share the remaining 440px.
        out = bar.distribute_taskbar_card_widths([500, 60, 500], 500)
        self.assertEqual(out[1], 60)
        self.assertAlmostEqual(out[0], 220)
        self.assertAlmostEqual(out[2], 220)
        self.assertAlmostEqual(sum(out), 500)
        # Equal cards shrink equally.
        out = bar.distribute_taskbar_card_widths([400, 400, 400, 400], 600)
        for w in out:
            self.assertAlmostEqual(w, 150)

    def test_taskbar_card_widths_respect_minimum_floor(self):
        out = bar.distribute_taskbar_card_widths([400] * 10, 200)
        self.assertTrue(all(w >= bar.TASKBAR_CARD_MIN_OUTER_PX for w in out), out)
        # When even the floors cannot fit, cards keep the floor rather than collapsing.
        out = bar.distribute_taskbar_card_widths([400] * 10, 100)
        self.assertTrue(all(w == bar.TASKBAR_CARD_MIN_OUTER_PX for w in out), out)
        out = bar.distribute_taskbar_card_widths([400] * 3, 0)
        self.assertTrue(all(w == bar.TASKBAR_CARD_MIN_OUTER_PX for w in out), out)

    def test_taskbar_layout_zero_and_one_window(self):
        self.assertEqual(bar.compute_taskbar_card_layout([], 1920, 80, 520), [])
        self.assertEqual(
            bar.compute_taskbar_card_layout([[], [], []], 1920, 80, 520), [[], [], []]
        )
        # One long title expands past the old 16-character (~150px) cap, up to the
        # per-card maximum width (#449).
        plan = bar.compute_taskbar_card_layout([[(600, True)], [], [], [], []], 1920, 80, 520)
        self.assertEqual(len(plan), 5)
        width, icon_only = plan[0][0]
        self.assertFalse(icon_only)
        self.assertGreater(width, 150)
        self.assertEqual(width, bar.TASKBAR_CARD_MAX_OUTER_PX)
        # A short single title is not stretched.
        plan = bar.compute_taskbar_card_layout([[(90, True)]], 1920, 80, 520)
        self.assertEqual(plan, [[(90.0, False)]])

    def test_taskbar_layout_few_windows_with_long_titles(self):
        plan = bar.compute_taskbar_card_layout(
            [[(600, True), (600, True)], [], [(600, True)], [], []], 1920, 80, 520
        )
        widths = [w for row in plan for w, _io in row]
        self.assertEqual(len(widths), 3)
        for w in widths:
            self.assertGreater(w, 150)
        self.assertFalse(any(io for row in plan for _w, io in row))

    def test_taskbar_layout_many_windows_shrink_then_icon_only(self):
        prev = None
        for n in (2, 4, 6, 8, 12, 20):
            plan = bar.compute_taskbar_card_layout([[(600, True)] * n], 1920, 80, 520)
            widths = [w for w, _io in plan[0]]
            self.assertEqual(len(widths), n)
            self.assertTrue(all(w >= 36 for w in widths), (n, widths))
            if prev is not None:
                self.assertLessEqual(max(widths), prev + 1e-6, (n, widths))
            prev = max(widths)
        plan = bar.compute_taskbar_card_layout([[(600, True)] * 20], 1920, 80, 520)
        self.assertTrue(all(io for _w, io in plan[0]))
        # Cards without an icon keep a label instead of collapsing.
        plan = bar.compute_taskbar_card_layout([[(600, False)] * 20], 1920, 80, 520)
        self.assertFalse(any(io for _w, io in plan[0]))
        self.assertTrue(all(w > 0 for w, _io in plan[0]))

    def test_taskbar_layout_scales_with_monitor_width_and_portrait(self):
        cards = [[(600, True), (600, True), (600, True)], [], [], [], []]
        def widths(mon_w, right=520):
            plan = bar.compute_taskbar_card_layout(cards, mon_w, 80, right)
            return [w for row in plan for w, _io in row]

        wide, full = widths(3840), widths(1920)
        narrow, portrait = widths(1366), widths(1080)
        self.assertGreaterEqual(min(wide), min(full))
        self.assertGreaterEqual(min(full), min(narrow))
        self.assertGreaterEqual(min(narrow), min(portrait))
        # Wide monitors have room for the natural width, but cards stop at the maximum (#449).
        self.assertEqual(min(wide), bar.TASKBAR_CARD_MAX_OUTER_PX)
        self.assertTrue(all(w > 0 for w in portrait))
        # Wider side pills (e.g. many tray icons) reduce the card budget.
        busy = widths(1920, 800)
        self.assertLessEqual(max(busy), max(full))

    def test_taskbar_layout_recalculates_on_rapid_open_close(self):
        seq = [1, 2, 5, 9, 3, 1, 0, 4]
        results = []
        for n in seq:
            plan = bar.compute_taskbar_card_layout(
                [[(500, True)] * n, [], [], [], []], 1920, 80, 520
            )
            results.append([w for row in plan for w, _io in row])
        self.assertEqual(results[0], results[5])  # back to 1 window restores the wide card
        self.assertEqual(results[6], [])
        self.assertGreater(results[0][0], results[2][0])
        self.assertGreater(results[4][0], results[3][0])

    def test_taskbar_label_cap_limits_allocation_and_keeps_short_titles(self):
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk, GLib
        except (ImportError, ValueError):
            self.skipTest("GTK3 introspection unavailable")
        if not Gtk.init_check()[0]:
            self.skipTest("no display")
        import math
        import textwrap

        src = Path(BAR_PY).read_text(encoding="utf-8")
        start = src.index("    class TaskbarLabelCap")
        end = src.index("    class DemiArchBarApp")
        ns = {"Gtk": Gtk, "math": math}
        exec(textwrap.dedent(src[start:end]), ns)
        cap_cls = ns["TaskbarLabelCap"]

        def pump():
            loop = GLib.MainLoop()
            GLib.timeout_add(250, lambda: (loop.quit(), False)[1])
            loop.run()

        win = Gtk.Window()
        win.set_default_size(900, 40)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        long_lbl = Gtk.Label(label="A very long window title that should ellipsize when capped")
        long_lbl.set_ellipsize(3)
        long_cap = cap_cls(long_lbl)
        short_lbl = Gtk.Label(label="Hi")
        short_lbl.set_ellipsize(3)
        short_cap = cap_cls(short_lbl)
        short_cap.set_cap(300)
        box.pack_start(long_cap, False, False, 0)
        box.pack_start(short_cap, False, False, 0)
        win.add(box)
        win.show_all()
        try:
            pump()
            natural = long_cap.get_allocation().width
            self.assertGreater(natural, 200)
            long_cap.set_cap(120)
            pump()
            self.assertEqual(long_cap.get_allocation().width, 120)
            self.assertTrue(long_lbl.get_layout().is_ellipsized())
            # Short title under a generous cap keeps its natural width (no stretching).
            short_nat = short_lbl.get_preferred_width()[1]
            self.assertEqual(short_cap.get_allocation().width, short_nat)
            long_cap.set_cap(None)
            pump()
            self.assertEqual(long_cap.get_allocation().width, natural)
        finally:
            win.destroy()

    def test_icon_only_card_labels_stay_hidden_after_show_all(self):
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk, GLib
        except (ImportError, ValueError):
            self.skipTest("GTK3 introspection unavailable")
        if not Gtk.init_check()[0]:
            self.skipTest("no display")
        import math
        import textwrap
        import types

        src = Path(BAR_PY).read_text(encoding="utf-8")
        ns = dict(vars(bar))
        ns.update({"Gtk": Gtk, "math": math})
        s1 = src.index("    class TaskbarLabelCap")
        e1 = src.index("    class DemiArchBarApp")
        exec(textwrap.dedent(src[s1:e1]), ns)
        s2 = src.index("        @staticmethod\n        def _widget_natural_width")
        e2 = src.index("        def _rebuild_workspaces(self):")
        exec(textwrap.dedent(src[s2:e2]), ns)
        cap_cls = ns["TaskbarLabelCap"]
        app = types.SimpleNamespace()
        app._widget_natural_width = ns["_widget_natural_width"]
        app._bottom_bar_width = types.MethodType(ns["_bottom_bar_width"], app)
        apply_widths = types.MethodType(ns["_apply_taskbar_card_widths"], app)

        def pump():
            loop = GLib.MainLoop()
            GLib.timeout_add(200, lambda: (loop.quit(), False)[1])
            loop.run()

        win = Gtk.Window()
        win.set_default_size(1920, 40)
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        left = Gtk.Label(label="Apps")
        left.set_size_request(80, -1)
        right = Gtk.Label(label="status")
        right.set_size_request(520, -1)
        ws = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        root.pack_start(left, False, False, 0)
        root.pack_start(ws, True, True, 0)
        root.pack_end(right, False, False, 0)
        win.add(root)
        cards = []
        for i in range(24):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            lbl = Gtk.Label(label=f"Long window title number {i}")
            lbl.set_ellipsize(3)
            cap = cap_cls(lbl)
            box.pack_start(cap, False, False, 0)
            ws.pack_start(box, False, False, 0)
            cards.append({"box": box, "cap": cap, "label": lbl, "has_icon": True})
        win._pills = (left, None, right)
        win._monitor = None
        win._taskbar_cards = [cards]
        try:
            win.show_all()
            pump()
            apply_widths(win)
            pump()
            self.assertTrue(all(not c["cap"].get_visible() for c in cards))
            # Re-showing the bar calls show_all(); icon-only labels must stay hidden.
            root.show_all()
            win.show_all()
            pump()
            for c in cards:
                self.assertFalse(c["cap"].get_visible())
                self.assertFalse(c["label"].get_visible())
            # Wider budget (few cards): labels come back and survive a later show_all().
            for c in cards[2:]:
                c["box"].hide()
            win._taskbar_cards = [cards[:2]]
            apply_widths(win)
            root.show_all()
            pump()
            for c in cards[:2]:
                self.assertTrue(c["cap"].get_visible())
                self.assertTrue(c["label"].get_visible())
                self.assertFalse(c["cap"].get_no_show_all())
                self.assertFalse(c["label"].get_no_show_all())
        finally:
            win.destroy()

    def test_taskbar_cards_use_pixel_caps_not_character_caps(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertNotIn("compute_taskbar_card_max_chars", src)
        self.assertNotIn("card_max_chars", src)
        self.assertIn("TaskbarLabelCap(lbl)", src)
        self.assertIn("self._apply_taskbar_card_widths(bot_w)", src)

    def test_resolve_monitor_name_scaled_and_connector_without_bogus_model_fallback(self):
        hypr_mons = {
            "DP-1": {"id": 0, "name": "DP-1", "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.0, "model": "U2720Q"},
            "HDMI-A-1": {"id": 1, "name": "HDMI-A-1", "width": 3840, "height": 2160, "x": 1920, "y": 0, "scale": 1.5, "model": "LG 4K"},
        }

        class Geo:
            def __init__(self, x, y, w, h):
                self.x, self.y, self.width, self.height = x, y, w, h

        class Mon:
            def __init__(self, x, y, w, h, model="", connector=None):
                self._geo = Geo(x, y, w, h)
                self._model = model
                self._conn = connector

            def get_geometry(self):
                return self._geo

            def get_model(self):
                return self._model

            def get_connector(self):
                return self._conn

        # Connector direct match
        self.assertEqual(bar.resolve_monitor_name(Mon(999, 999, 100, 100, connector="HDMI-A-1"), hypr_mons), "HDMI-A-1")
        # Scaled 1.5x monitor with shifted x (matches logical 2560x1440 size)
        self.assertEqual(bar.resolve_monitor_name(Mon(1280, 0, 2560, 1440, model="Unknown"), hypr_mons), "HDMI-A-1")
        # Unmatched geometry falls back to focused_monitor, never raw hardware model string
        self.assertEqual(bar.resolve_monitor_name(Mon(9999, 9999, 800, 600, model="Bogus Hardware Model"), hypr_mons, "DP-1"), "DP-1")

    def test_filter_clients_for_monitor_avoids_multi_monitor_duplication(self):
        mons = {"DP-1": {"id": 0}, "HDMI-A-1": {"id": 1}}
        clients = [
            {"address": "0x1", "monitor": 0},
            {"address": "0x2", "monitor": 1},
        ]
        # Single active bar shows all clients
        self.assertEqual(len(bar.filter_clients_for_monitor(clients, "DP-1", mons, active_monitor_count=1)), 2)
        # Multiple active bars filter per monitor
        dp1 = bar.filter_clients_for_monitor(clients, "DP-1", mons, active_monitor_count=2)
        hdmi = bar.filter_clients_for_monitor(clients, "HDMI-A-1", mons, active_monitor_count=2)
        self.assertEqual([c["address"] for c in dp1], ["0x1"])
        self.assertEqual([c["address"] for c in hdmi], ["0x2"])

    def test_preview_position_clamps_within_monitor(self):
        self.assertEqual(bar.compute_preview_position(100, 120, 240, 1920, 44, gap=8), (40, 52))
        self.assertEqual(bar.compute_preview_position(0, 40, 300, 1920, 44, gap=8), (4, 52))
        self.assertEqual(bar.compute_preview_position(1850, 60, 300, 1920, 44, gap=8), (1616, 52))

    def test_coalescing_background_worker_offloads_and_coalesces(self):
        import threading
        import time

        started = threading.Event()
        release = threading.Event()
        calls = []
        applied = []

        def fetch():
            calls.append(threading.current_thread().name)
            started.set()
            release.wait(timeout=2.0)
            return len(calls)

        def dispatch(fn, arg):
            fn(arg)

        worker = bar.CoalescingBackgroundWorker(fetch, applied.append, dispatch)
        self.assertTrue(worker.trigger())
        self.assertTrue(started.wait(timeout=2.0))
        # Overlapping triggers while running coalesce into a single follow-up pass
        self.assertFalse(worker.trigger())
        self.assertFalse(worker.trigger())
        release.set()
        deadline = time.monotonic() + 2.0
        while len(applied) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(calls), 2)
        self.assertEqual(applied, [1, 2])
        self.assertNotIn(threading.current_thread().name, calls)

    def test_hyprland_fullscreen_minimized_events_and_nmcli_externally_connected(self):
        st = bar.HyprlandState()
        for line in ("fullscreen>>1", "fullscreenv2>>1,0xabc", "minimized>>0xabc,1", "changetags>>0xabc,demiarch-minimized"):
            dirty = st.apply_event(line)
            self.assertIn("clients", dirty)
            self.assertIn("workspaces", dirty)

        from unittest import mock

        fake_proc = mock.Mock(returncode=0, stdout="ethernet:connected (externally):enp3s0\n")
        with mock.patch.object(bar.subprocess, "run", return_value=fake_proc):
            net = bar.read_network_status()
        self.assertEqual(net["state"], "ethernet")
        self.assertIn("Wired", net["text"])

    def test_taskbar_transition_has_active_and_source_invariants(self):
        tr = bar.TaskbarTransitionState()
        tr.sync(["0x1"])
        self.assertTrue(tr.has_active())
        for _ in range(80):
            tr.tick(0.05)
        self.assertFalse(tr.has_active())

        with open(BAR_PY, "r", encoding="utf-8") as fh:
            src = fh.read()
        # Visual & functional wiring invariants
        self.assertIn("card_ev.set_visible_window(False)", src)
        self.assertIn("ev.set_visible_window(False)", src)
        self.assertIn("menu_box.set_no_show_all(True)", src)
        self.assertIn("tray_box.set_no_show_all(True)", src)
        self.assertIn("win._monitor = monitor", src)
        self.assertIn("GtkLayerShell.Layer.OVERLAY", src)
        self.assertIn("self._clear_drag_visuals(bw)", src)
        self.assertIn("def _window_rect_for_widget", src)
        self.assertIn("def _ensure_anim_timer", src)
        # Keep Layer.BOTTOM for rofi-backdrop.py (Layer.TOP)
        self.assertIn("GtkLayerShell.Layer.BOTTOM", src)


class TestClickLaunchEnvironment(unittest.TestCase):
    """Bar-click launches must not inherit bar.sh's gtk-layer-shell LD_PRELOAD."""

    def test_sanitized_env_strips_unversioned_layer_shell(self):
        env = bar._sanitized_spawn_env(
            {"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so", "PATH": "/usr/bin"}
        )
        self.assertNotIn("LD_PRELOAD", env)
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_sanitized_env_strips_versioned_layer_shell(self):
        env = bar._sanitized_spawn_env({"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so.0"})
        self.assertNotIn("LD_PRELOAD", env)
        env = bar._sanitized_spawn_env(
            {"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so.0:/usr/lib/libgtk-layer-shell.so"}
        )
        self.assertNotIn("LD_PRELOAD", env)

    def test_sanitized_env_preserves_unrelated_preloads(self):
        env = bar._sanitized_spawn_env(
            {"LD_PRELOAD": "/opt/lib/libfoo.so:/usr/lib/libgtk-layer-shell.so.0 libbar.so"}
        )
        self.assertEqual(env["LD_PRELOAD"], "/opt/lib/libfoo.so:libbar.so")

    def test_sanitized_env_defaults_to_process_environment_copy(self):
        from unittest import mock

        with mock.patch.dict(os.environ, {"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so"}):
            env = bar._sanitized_spawn_env()
            self.assertNotIn("LD_PRELOAD", env)
            self.assertEqual(os.environ["LD_PRELOAD"], "/usr/lib/libgtk-layer-shell.so")

    def test_spawn_detached_uses_sanitized_env_and_detached_stdio(self):
        from unittest import mock

        preload = {"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so:libkeep.so"}
        with mock.patch.dict(os.environ, preload):
            with mock.patch.object(bar.subprocess, "Popen") as popen:
                bar._spawn_detached(["launcher.sh", "--anchor", "southwest"])
        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["launcher.sh", "--anchor", "southwest"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["close_fds"], True)
        self.assertIs(kwargs["start_new_session"], True)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"]["LD_PRELOAD"], "libkeep.so")



class TestFollowDraggedWindowSetting(unittest.TestCase):
    """Issue #339: follow_dragged_window modes (never, empty, always) and CLI/config."""

    def test_config_default_validation_and_aliases(self):
        self.assertEqual(bar.DEFAULT_CONFIG["follow_dragged_window"], "never")
        self.assertEqual(bar.validate_config({})["follow_dragged_window"], "never")
        self.assertEqual(
            bar.validate_config({"follow_dragged_window": "bogus"})["follow_dragged_window"],
            "never",
        )
        self.assertEqual(
            bar.validate_config({"follow_dragged_window": "when-empty"})["follow_dragged_window"],
            "empty",
        )
        cfg = bar.validate_config({})
        for raw, expected in (
            ("never", "never"),
            ("empty", "empty"),
            ("when-empty", "empty"),
            ("when_empty", "empty"),
            ("always", "always"),
        ):
            updated = bar.set_config_key(cfg, "follow_dragged_window", raw)
            self.assertEqual(updated["follow_dragged_window"], expected)
        with self.assertRaises(ValueError):
            bar.set_config_key(cfg, "follow_dragged_window", "sometimes")

    def test_should_follow_dragged_window_modes(self):
        # never: never follows, even if source workspace becomes empty
        self.assertFalse(bar.should_follow_dragged_window("never", 1, 1, active_workspace=1))
        self.assertFalse(bar.should_follow_dragged_window("never", 1, 3, active_workspace=1))
        # empty: follows ONLY if source workspace is active and left empty (<= 1 window)
        self.assertTrue(bar.should_follow_dragged_window("empty", 1, 1, active_workspace=1))
        self.assertFalse(bar.should_follow_dragged_window("empty", 1, 2, active_workspace=1))
        self.assertFalse(bar.should_follow_dragged_window("empty", 2, 1, active_workspace=1))
        # always: follows regardless of remaining windows
        self.assertTrue(bar.should_follow_dragged_window("always", 1, 1, active_workspace=1))
        self.assertTrue(bar.should_follow_dragged_window("always", 1, 3, active_workspace=1))

    def _run_drag(self, target, follow_mode, source_window_count, active_workspace=1, source_ws=1):
        dnd = bar.ChromeDragController()
        ws_rects = {1: (100, 1036, 160, 44), 2: (270, 1036, 120, 44), 3: (400, 1036, 120, 44)}
        card_rects = {"0xabc": (120, 1040, 120, 36)}
        new_slot = (540, 1036, 44, 44)
        dnd.begin("0xabc", source_ws, 150, 1055)
        if target == "pill":
            drop_x = 310 if source_ws != 2 else 440
            dnd.update(drop_x, 1055, ws_rects, card_rects, new_ws_rect=new_slot)
        else:
            dnd.update(560, 1055, ws_rects, card_rects, new_ws_rect=new_slot)
        return dnd.finish(
            [1, 2, 3],
            follow_mode=follow_mode,
            source_window_count=source_window_count,
            active_workspace=active_workspace,
        )

    def test_drag_follow_modes_for_existing_pill_and_new_workspace_slot(self):
        for target, expected_kind, expected_ws in (
            ("pill", "move_workspace", 2),
            ("new", "new_workspace", 4),
        ):
            # never: silent even with 1 window on active workspace
            act = self._run_drag(target, "never", source_window_count=1, active_workspace=1)
            self.assertEqual(act.kind, expected_kind)
            self.assertTrue(act.silent)
            self.assertEqual(
                act.hyprctl_commands(),
                [[f'hl.dsp.window.move({{ window = "address:0xabc", workspace = {expected_ws}, follow = false }})']],
            )

            # empty + 1 window on active workspace -> follow = true
            act = self._run_drag(target, "empty", source_window_count=1, active_workspace=1)
            self.assertEqual(act.kind, expected_kind)
            self.assertFalse(act.silent)
            self.assertEqual(
                act.hyprctl_commands(),
                [[f'hl.dsp.window.move({{ window = "address:0xabc", workspace = {expected_ws}, follow = true }})']],
            )

            # empty + 2 windows on active workspace -> follow = false
            act = self._run_drag(target, "empty", source_window_count=2, active_workspace=1)
            self.assertEqual(act.kind, expected_kind)
            self.assertTrue(act.silent)
            self.assertEqual(
                act.hyprctl_commands(),
                [[f'hl.dsp.window.move({{ window = "address:0xabc", workspace = {expected_ws}, follow = false }})']],
            )

            # empty + 1 window on INACTIVE workspace (src=2, active=1) -> follow = false
            act = self._run_drag(target, "empty", source_window_count=1, active_workspace=1, source_ws=2)
            self.assertEqual(act.kind, expected_kind)
            self.assertTrue(act.silent)

            # always + 2 windows on active workspace -> follow = true
            act = self._run_drag(target, "always", source_window_count=2, active_workspace=1)
            self.assertEqual(act.kind, expected_kind)
            self.assertFalse(act.silent)
            self.assertEqual(
                act.hyprctl_commands(),
                [[f'hl.dsp.window.move({{ window = "address:0xabc", workspace = {expected_ws}, follow = true }})']],
            )

    def test_same_workspace_reorder_never_switches_workspaces_in_any_mode(self):
        for mode in ("never", "empty", "always"):
            dnd = bar.ChromeDragController()
            ws_rects = {1: (100, 1036, 300, 44)}
            card_rects = {"0x1": (110, 1040, 100, 36), "0x2": (220, 1040, 100, 36)}
            dnd.begin("0x1", 1, 150, 1055)
            dnd.update(285, 1055, ws_rects, card_rects)
            action = dnd.finish([1, 2], follow_mode=mode, source_window_count=2, active_workspace=1)
            self.assertEqual(action.kind, "reorder")
            self.assertEqual(
                action.hyprctl_commands(),
                [
                    ['hl.dsp.focus({ window = "address:0x1" })'],
                    ['hl.dsp.window.swap({ direction = "r" })'],
                ],
            )

    def test_cli_get_set_status_follow_dragged_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["XDG_CONFIG_HOME"] = os.path.join(tmp, "cfg")
            env["XDG_RUNTIME_DIR"] = os.path.join(tmp, "run")

            # Default get
            res = subprocess.run(
                [sys.executable, BAR_PY, "get", "follow_dragged_window"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout.strip(), "never")

            # Dry-run set does not persist
            res = subprocess.run(
                [sys.executable, BAR_PY, "set", "follow_dragged_window", "when-empty", "--dry-run", "--json"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(res.returncode, 0)
            payload = json.loads(res.stdout)
            self.assertTrue(payload["dry_run"])
            self.assertEqual(payload["value"], "empty")
            self.assertFalse(os.path.exists(os.path.join(tmp, "cfg", "demiarch", "bar.json")))

            # Real set persists canonical value and reflects in status --json
            res = subprocess.run(
                [sys.executable, BAR_PY, "set", "follow_dragged_window", "when-empty"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(res.returncode, 0)
            res_st = subprocess.run(
                [sys.executable, BAR_PY, "status", "--json"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(res_st.returncode, 0)
            self.assertEqual(json.loads(res_st.stdout)["follow_dragged_window"], "empty")

            # Invalid value exits non-zero
            res_bad = subprocess.run(
                [sys.executable, BAR_PY, "set", "follow_dragged_window", "sometimes"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(res_bad.returncode, 2)


class TestNoPersistingBarMenuPill(unittest.TestCase):
    """Bar buttons open their menus without a persisting pill picture (#402)."""

    def test_screen_origin_top_and_bottom_edges(self):
        # Still used to place tray context menus (#397).
        self.assertEqual(bar.bar_pill_screen_origin("top", (0, 0, 1920, 1080), 44), (0, 0))
        self.assertEqual(bar.bar_pill_screen_origin("bottom", (0, 0, 1920, 1080), 44), (0, 1036))
        # Second monitor offset.
        self.assertEqual(
            bar.bar_pill_screen_origin("bottom", (1920, 100, 2560, 1440), 44), (1920, 1496)
        )
        self.assertEqual(bar.bar_pill_screen_origin("top", (1920, 100, 2560, 1440), 44), (1920, 100))

    def test_bar_does_not_save_a_clicked_pill_picture(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        for gone in (
            "menu-source",
            "DEMIARCH_BAR_MENU_SOURCE",
            "_open_bar_menu",
            "_record_bar_menu_source",
            "pill.draw(cr)",
        ):
            self.assertNotIn(gone, src)
        for gone in ("bar_menu_source_path", "clear_bar_menu_source", "BAR_MENU_SOURCE_ENV"):
            self.assertFalse(hasattr(bar, gone), gone)

    def test_menu_buttons_spawn_their_menus_directly(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        for cmd in (
            '[os.path.join(config_home(), "hypr", "launcher.sh"), "--anchor", "southwest"]',
            '[os.path.join(config_home(), "hypr", "settings.sh"), "--anchor", "northwest"]',
            '[os.path.join(config_home(), "hypr", "power.sh"), "--anchor", "northeast"]',
            '[os.path.join(config_home(), "hypr", "calendar-panel.py")]',
            '_spawn_detached(updates_click_cmd("bottom"))',
        ):
            self.assertIn(cmd, src)

    def test_spawn_detached_does_not_pass_a_record_path(self):
        from unittest import mock

        with mock.patch.object(bar.subprocess, "Popen") as popen:
            bar._spawn_detached(["settings.sh"])
        env = popen.call_args.kwargs["env"]
        self.assertNotIn("DEMIARCH_BAR_MENU_SOURCE", env)



class TestHyprlandRoundingPowerPixels(unittest.TestCase):
    """Headless Cairo pixel checks for Hyprland's rounding exponent on demiarch-bar (#406)."""

    SCALE = 16

    @classmethod
    def setUpClass(cls):
        try:
            import cairo
        except ImportError:
            raise unittest.SkipTest("pycairo is required for Cairo pixel checks")
        cls.cairo = cairo

    def _cfg(self, **kw):
        cfg = dict(bar.DEFAULT_CONFIG)
        cfg.update(kw)
        return cfg

    def _render_pill(self, edge, slot, width, height, cfg, flush=None):
        scale = self.SCALE
        flush = cfg.get("edge_flush", True) if flush is None else flush
        surf = self.cairo.ImageSurface(
            self.cairo.FORMAT_ARGB32, int(width * scale), int(height * scale)
        )
        cr = self.cairo.Context(surf)
        cr.scale(scale, scale)
        radii = bar.pill_corner_radii(edge, slot, cfg["rounding"], flush)
        edges = bar.pill_visible_edges(edge, slot, flush)
        px, py, pw, ph = bar.compute_pill_draw_rect(
            width,
            height,
            edges,
            cfg["border_size"],
            outer_ring=cfg["outer_border_ring"],
            outer_ring_size=bar.outer_ring_width(cfg),
        )
        bar._draw_superellipse_pill(
            cr, px, py, pw, ph, radii, edges, cfg, bar.DEFAULT_PALETTE, 45.0
        )
        surf.flush()
        return surf

    def _pixel(self, surf, x, y):
        """Return (r, g, b, a) in 0..255 for device pixel (x, y)."""
        if x < 0 or y < 0 or x >= surf.get_width() or y >= surf.get_height():
            return (0, 0, 0, 0)
        data = surf.get_data()
        i = y * surf.get_stride() + x * 4
        b, g, r, a = data[i], data[i + 1], data[i + 2], data[i + 3]
        if a:
            r, g, b = (min(255, round(c * 255 / a)) for c in (r, g, b))
        return (r, g, b, a)

    def _alpha_at(self, surf, lx, ly):
        """Alpha at logical coordinate (lx, ly), sampled at the containing pixel."""
        return self._pixel(surf, int(math.floor(lx * self.SCALE)), int(math.floor(ly * self.SCALE)))[3]

    def _diagonal_axis_inset(self, surf, corner_x, corner_y, sx, sy, threshold=128):
        """Axis distance from a corner to the silhouette along the 45-degree diagonal.

        (sx, sy) point inward from the corner along each axis (-1 or +1).
        """
        step = 1.0 / (self.SCALE * 4)
        t = 0.0
        while t < 30.0:
            lx = corner_x + sx * t
            ly = corner_y + sy * t
            # Sample the pixel that contains the point, nudged inward so the corner itself is inside.
            x = int(math.floor(lx * self.SCALE + (0.5 if sx > 0 else -0.5)))
            y = int(math.floor(ly * self.SCALE + (0.5 if sy > 0 else -0.5)))
            if self._pixel(surf, x, y)[3] > threshold:
                return t
            t += step
        return None

    @staticmethod
    def _outer_radius(rounding, power, border=3.0, ring=True):
        radius = bar.hyprland_corner_radius(rounding, power)
        if radius <= 0.0:
            return 0.0
        return radius + border + (border if ring else 0.0)

    @staticmethod
    def _axis_inset(radius, power):
        return radius * (1.0 - 2.0 ** (-1.0 / power))

    def test_rounded_corner_pixels_are_transparent_and_interior_is_opaque(self):
        cfg = self._cfg()
        width, height = 300.0, 44.0
        surf = self._render_pill("top", "left", width, height, cfg)
        # Top-left pill: only the bottom-right corner faces into the screen.
        corner = self._pixel(surf, surf.get_width() - 1, surf.get_height() - 1)
        self.assertEqual(corner[3], 0, "outermost bottom-right corner pixel should be transparent")
        # Screen-flush corners stay square and reach the screen edge.
        self.assertGreater(self._pixel(surf, 0, 0)[3], 200)
        self.assertGreater(self._pixel(surf, surf.get_width() - 1, 0)[3], 200)
        self.assertGreater(self._pixel(surf, 0, surf.get_height() - 1)[3], 200)
        # Interior surface is painted.
        self.assertGreater(self._alpha_at(surf, width / 2.0, height / 2.0), 200)

        # Bottom edge away from the corner: black outer ring, then gradient border, then surface.
        x = int(width / 2.0 * self.SCALE)
        column = [self._pixel(surf, x, y) for y in range(surf.get_height() - 1, surf.get_height() - 1 - 9 * self.SCALE, -1)]
        ring = column[int(1.0 * self.SCALE)]
        border = column[int(4.0 * self.SCALE)]
        surface = column[int(8.0 * self.SCALE)]
        self.assertGreater(ring[3], 200)
        self.assertLess(max(ring[0], ring[1], ring[2]), 20, f"outer ring should be black, got {ring}")
        self.assertGreater(border[3], 200)
        self.assertGreater(max(border[0], border[1], border[2]), 60, f"gradient border missing, got {border}")
        self.assertGreater(surface[3], 200)
        self.assertNotEqual(surface[:3], border[:3])

    def test_diagonal_matches_hyprland_superellipse_exponent(self):
        width, height = 300.0, 44.0
        cfg = self._cfg()
        self.assertEqual(cfg["rounding"], 7.0)
        self.assertEqual(cfg["rounding_power"], 10.0)
        surf = self._render_pill("top", "left", width, height, cfg)
        measured = self._diagonal_axis_inset(surf, width, height, -1, -1)
        expected = self._axis_inset(self._outer_radius(7.0, 10.0), 10.0)
        circular = self._axis_inset(self._outer_radius(7.0, 2.0), 2.0)
        unscaled = self._axis_inset(7.0 + 3.0 + 3.0, 10.0)
        self.assertIsNotNone(measured)
        self.assertAlmostEqual(measured, expected, delta=0.12)
        # Distinct from a circular arc of the same configured rounding and from the unscaled
        # exponent-10 corner that looks nearly square.
        self.assertGreater(abs(measured - circular), 0.6)
        self.assertGreater(measured - unscaled, 1.2)
        self.assertGreater(measured, 2.0, "corner rounding should stay clearly visible")

    def test_other_pills_and_floating_pills_keep_rounded_corners(self):
        cfg = self._cfg()
        cases = [
            ("top", "center", 310.0, 44.0, True, [(0.0, 44.0, 1, -1), (310.0, 44.0, -1, -1)]),
            ("top", "right", 220.0, 44.0, True, [(0.0, 44.0, 1, -1)]),
            ("bottom", "left", 200.0, 44.0, True, [(200.0, 0.0, -1, 1)]),
            ("bottom", "right", 220.0, 44.0, True, [(0.0, 0.0, 1, 1)]),
            ("top", "left", 200.0, 44.0, False, [
                (0.0, 0.0, 1, 1), (200.0, 0.0, -1, 1), (200.0, 44.0, -1, -1), (0.0, 44.0, 1, -1)
            ]),
        ]
        for edge, slot, width, height, flush, corners in cases:
            surf = self._render_pill(edge, slot, width, height, cfg, flush=flush)
            for cx, cy, sx, sy in corners:
                x = 0 if cx == 0.0 else surf.get_width() - 1
                y = 0 if cy == 0.0 else surf.get_height() - 1
                self.assertEqual(
                    self._pixel(surf, x, y)[3], 0, f"{edge}/{slot} flush={flush} corner {(cx, cy)} square"
                )
                inset = self._diagonal_axis_inset(surf, cx, cy, sx, sy)
                self.assertIsNotNone(inset)
                self.assertGreater(inset, 0.8, f"{edge}/{slot} flush={flush} corner {(cx, cy)}")
            self.assertGreater(self._alpha_at(surf, width / 2.0, height / 2.0), 200)

    def test_edge_cases_zero_small_large_radius_and_circular_power(self):
        width, height = 300.0, 44.0

        # r = 0: square corner, outermost pixel painted.
        cfg = self._cfg(rounding=0.0)
        surf = self._render_pill("top", "left", width, height, cfg)
        self.assertGreater(self._pixel(surf, surf.get_width() - 1, surf.get_height() - 1)[3], 200)

        # Small radius: rounding 1, power 10 -> rendered radius 5, plus 6px of borders.
        cfg = self._cfg(rounding=1.0)
        surf = self._render_pill("top", "left", width, height, cfg)
        self.assertEqual(self._pixel(surf, surf.get_width() - 1, surf.get_height() - 1)[3], 0)
        measured = self._diagonal_axis_inset(surf, width, height, -1, -1)
        self.assertAlmostEqual(measured, self._axis_inset(self._outer_radius(1.0, 10.0), 10.0), delta=0.12)

        # Scaled radius 35 exceeds min(w, h) / 2 of the 44px pill, but the opposite corners are
        # square on a flush pill, so the full Hyprland radius is kept.
        self.assertGreater(bar.hyprland_corner_radius(7.0, 10.0), height / 2.0)
        cfg = self._cfg()
        surf = self._render_pill("top", "left", width, height, cfg)
        measured = self._diagonal_axis_inset(surf, width, height, -1, -1)
        clamped_outer = height / 2.0 + 3.0
        self.assertGreater(measured, self._axis_inset(clamped_outer, 10.0) + 0.5)

        # Floating pill: all four corners rounded, so each radius is limited to half the side.
        surf = self._render_pill("top", "left", 200.0, 44.0, cfg, flush=False)
        for x, y in ((0, 0), (surf.get_width() - 1, 0), (surf.get_width() - 1, surf.get_height() - 1), (0, surf.get_height() - 1)):
            self.assertEqual(self._pixel(surf, x, y)[3], 0)
        self.assertEqual(bar.fit_corner_radii(200.0, 44.0, (41.0, 41.0, 41.0, 41.0)), (22.0, 22.0, 22.0, 22.0))
        self.assertEqual(bar.fit_corner_radii(295.5, 44.0, (0.0, 0.0, 41.0, 0.0)), (0.0, 0.0, 41.0, 0.0))

        # p = 2 keeps circular arcs at the configured radius (scale factor 1).
        cfg = self._cfg(rounding_power=2.0)
        surf = self._render_pill("top", "left", width, height, cfg)
        self.assertEqual(self._pixel(surf, surf.get_width() - 1, surf.get_height() - 1)[3], 0)
        measured = self._diagonal_axis_inset(surf, width, height, -1, -1)
        self.assertAlmostEqual(measured, self._axis_inset(13.0, 2.0), delta=0.12)



class TestTranslucentInteriorsAndSavedRounding(unittest.TestCase):
    """Border bands must not fill translucent interiors, and saved bar.json must not pin 2.0 (#406)."""

    @classmethod
    def setUpClass(cls):
        try:
            import cairo
        except ImportError:
            raise unittest.SkipTest("pycairo is required for Cairo pixel checks")
        cls.cairo = cairo

    def _bgra(self, surf, x, y):
        data = surf.get_data()
        i = y * surf.get_stride() + x * 4
        return tuple(data[i:i + 4])

    def test_pill_interior_keeps_translucent_surface(self):
        cairo = self.cairo
        cfg = dict(bar.DEFAULT_CONFIG)
        width, height = 300, 44
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cr = cairo.Context(surf)
        radii = bar.pill_corner_radii("top", "left", cfg["rounding"], True)
        edges = bar.pill_visible_edges("top", "left", True)
        px, py, pw, ph = bar.compute_pill_draw_rect(width, height, edges, cfg["border_size"])
        bar._draw_superellipse_pill(cr, px, py, pw, ph, radii, edges, cfg, bar.DEFAULT_PALETTE, 45.0)
        surf.flush()
        b, g, r, a = self._bgra(surf, 150, 20)
        expected_a = int(round(0.88 * 255))
        self.assertLess(a, 255, "pill interior must stay translucent")
        self.assertAlmostEqual(a, expected_a, delta=2)
        sr, sg, sb, _ = bar.hex_to_rgba(bar.DEFAULT_PALETTE["surface"], 1.0)
        # Premultiplied storage: compare un-premultiplied channels with the surface color.
        got = tuple(round(c * 255 / a) for c in (r, g, b))
        want = tuple(round(c * 255) for c in (sr, sg, sb))
        for gch, wch in zip(got, want):
            self.assertAlmostEqual(gch, wch, delta=3)
        # Border and ring are still drawn on the bottom edge.
        edge = [self._bgra(surf, 150, y) for y in range(height - 1, height - 8, -1)]
        self.assertTrue(any(px[3] > 200 and max(px[0], px[1], px[2]) < 20 for px in edge), edge)
        self.assertTrue(any(px[3] > 200 and max(px[0], px[1], px[2]) > 60 for px in edge), edge)

    def _held_card(self, minimized):
        cairo = self.cairo
        anim = bar.HeldCardDragAnimator()
        anim.phase = "dragging"
        anim.origin_rect = (10.0, 10.0, 120.0, 28.0)
        anim.current_x = 10.0
        anim.current_y = 10.0
        anim.opacity = 1.0
        anim.lift = 0.0
        anim.minimized = minimized
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 160, 60)
        cr = cairo.Context(surf)
        bar._draw_held_drag_card(cr, anim, dict(bar.DEFAULT_CONFIG), bar.DEFAULT_PALETTE, 45.0)
        surf.flush()
        return self._bgra(surf, 70, 24)

    def test_held_card_interior_keeps_translucent_fill(self):
        for minimized, fill_alpha in ((False, 0.98), (True, 0.78)):
            b, g, r, a = self._held_card(minimized)
            self.assertLess(a, 255, f"minimized={minimized}")
            self.assertAlmostEqual(a, int(round(fill_alpha * 255)), delta=2, msg=f"minimized={minimized}")
            # Interior is the card gradient, not the darker outline: alpha matches the fill.
            self.assertGreater(max(r, g, b), 100)

    def _hyprctl(self):
        return lambda args, timeout=2.0: (
            {"option": "decoration:rounding", "int": 7, "set": True}
            if args == ["getoption", "decoration:rounding"]
            else {"option": "decoration:rounding_power", "float": 10.0, "set": True}
        )

    def test_legacy_saved_rounding_power_follows_hyprland(self):
        orig = bar.hyprctl_json
        bar.hyprctl_json = self._hyprctl()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "bar.json")
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"auto_hide": True, "rounding": 7.0, "rounding_power": 2.0, "version": 1}, fh)
                cfg = bar.load_config(path, resolve_hyprland=True)
                self.assertEqual(cfg["rounding_power"], 10.0)
                self.assertTrue(cfg["auto_hide"])

                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"rounding_power": 4.0}, fh)
                self.assertEqual(bar.load_config(path, resolve_hyprland=True)["rounding_power"], 4.0)

                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"rounding_power": 2.0, "rounding_power_explicit": True}, fh)
                self.assertEqual(bar.load_config(path, resolve_hyprland=True)["rounding_power"], 2.0)
        finally:
            bar.hyprctl_json = orig

    def test_saving_unrelated_setting_does_not_persist_rounding(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"auto_hide": False, "rounding": 7.0, "rounding_power": 2.0}, fh)
            cfg = bar.load_config(path)
            cfg["auto_hide"] = True
            cfg["follow_dragged_window"] = "always"
            bar.save_config(cfg, path)
            with open(path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertNotIn("rounding", saved)
            self.assertNotIn("rounding_power", saved)
            self.assertTrue(saved["auto_hide"])

    def test_explicit_rounding_power_override_is_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bar.json")
            cfg = bar.load_config(path)
            updated = bar.set_config_key(cfg, "rounding_power", "2")
            bar.save_config(updated, path, explicit_keys=("rounding_power",))
            with open(path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["rounding_power"], 2.0)
            self.assertTrue(saved["rounding_power_explicit"])
            orig = bar.hyprctl_json
            bar.hyprctl_json = self._hyprctl()
            try:
                self.assertEqual(bar.load_config(path, resolve_hyprland=True)["rounding_power"], 2.0)
                # An unrelated save keeps the explicit override.
                again = bar.load_config(path)
                again["auto_hide"] = True
                bar.save_config(again, path)
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.assertEqual(saved["rounding_power"], 2.0)
                self.assertTrue(saved["rounding_power_explicit"])
            finally:
                bar.hyprctl_json = orig


class TestRoundingConfigMigration(unittest.TestCase):
    """OLED migration and hand-edited rounding in bar.json (#406)."""

    def _hyprctl(self):
        return lambda args, timeout=2.0: (
            {"option": "decoration:rounding", "int": 7, "set": True}
            if args == ["getoption", "decoration:rounding"]
            else {"option": "decoration:rounding_power", "float": 10.0, "set": True}
        )

    def test_oled_migration_does_not_write_resolved_rounding_power(self):
        orig = bar.hyprctl_json
        bar.hyprctl_json = self._hyprctl()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "bar.json")
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(
                        {"oled": {"enabled": True}, "rounding": 7.0, "rounding_power": 2.0},
                        fh,
                    )
                cfg = bar.load_config(path, resolve_hyprland=True)
                self.assertEqual(cfg["rounding_power"], 10.0)
                self.assertTrue(cfg["auto_hide"])
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.assertNotIn("oled", saved)
                self.assertNotIn("rounding_power", saved)
                self.assertNotIn("rounding_power_explicit", saved)
                self.assertNotIn("rounding", saved)
                again = bar.load_config(path, resolve_hyprland=True)
                self.assertEqual(again["rounding_power"], 10.0)
        finally:
            bar.hyprctl_json = orig

    def test_hand_edited_rounding_survives_unrelated_save(self):
        orig = bar.hyprctl_json
        bar.hyprctl_json = self._hyprctl()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "bar.json")
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"rounding": 12.0, "rounding_power": 2.0, "auto_hide": False}, fh)
                cfg = bar.load_config(path)
                cfg["auto_hide"] = True
                bar.save_config(cfg, path)
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.assertEqual(saved["rounding"], 12.0)
                self.assertNotIn("rounding_power", saved)
                self.assertEqual(bar.load_config(path, resolve_hyprland=True)["rounding"], 12.0)

                # Legacy staging rounding equal to Hyprland's current rounding is not pinned.
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"rounding": 7.0, "rounding_power": 2.0}, fh)
                bar.save_config(bar.load_config(path), path)
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.assertNotIn("rounding", saved)
        finally:
            bar.hyprctl_json = orig


class TestBrowserTaskbarTitlesAndCardMaxWidth(unittest.TestCase):
    """Browser taskbar title cleanup and the per-card maximum width (#449)."""

    def test_strips_trailing_browser_suffix(self):
        cases = [
            ("New Tab - Brave", "brave-browser", "New Tab"),
            ("Inbox (3) - Google Chrome", "google-chrome", "Inbox (3)"),
            ("Docs - Chromium", "chromium", "Docs"),
            ("Article - Mozilla Firefox", "firefox", "Article"),
            ("Article \u2014 Mozilla Firefox", "firefox", "Article"),
            ("Article \u2013 Mozilla Firefox", "firefox", "Article"),
            ("Article \u2014 Mozilla Firefox Private Browsing", "firefox", "Article"),
            ("Tab - Zen Browser", "zen", "Tab"),
            ("Tab - LibreWolf", "librewolf", "Tab"),
            ("Tab - Vivaldi", "vivaldi-stable", "Tab"),
            ("Tab - Microsoft Edge", "microsoft-edge", "Tab"),
            ("Tab - Opera", "opera", "Tab"),
            ("Tab - Floorp", "floorp", "Tab"),
            ("Tab - Waterfox", "waterfox", "Tab"),
            ("Mail - Google Chrome (Work)", "google-chrome", "Mail"),
            ("news - brave", "Brave-browser", "news"),
        ]
        for title, cls, want in cases:
            with self.subTest(title=title, cls=cls):
                self.assertEqual(bar.format_taskbar_title(title, cls), want)

    def test_truncates_browser_titles_at_colon_space(self):
        self.assertEqual(
            bar.format_taskbar_title(
                "Website - path: long description - Brave", "brave-browser"
            ),
            "Website - path",
        )
        self.assertEqual(
            bar.format_taskbar_title("GitHub: Where the world builds software", "firefox"),
            "GitHub",
        )
        # First ": " wins; later ones are dropped with the rest.
        self.assertEqual(
            bar.format_taskbar_title("A: b: c - Chromium", "chromium"), "A"
        )

    def test_keeps_urls_and_ports_without_colon_space(self):
        for title in ("https://example.com", "http://localhost:8080/app", "localhost:8080"):
            with self.subTest(title=title):
                self.assertEqual(
                    bar.format_taskbar_title(title + " - Brave", "brave-browser"), title
                )
                self.assertEqual(bar.format_taskbar_title(title, "firefox"), title)

    def test_suffix_detection_without_known_class(self):
        self.assertEqual(bar.format_taskbar_title("Something: detail - Brave", ""), "Something")
        self.assertEqual(
            bar.format_taskbar_title("Something - Mozilla Firefox", "unknown-app"), "Something"
        )

    def test_browser_class_matching(self):
        for cls in (
            "brave-browser",
            "brave-origin",
            "google-chrome",
            "chromium",
            "firefox",
            "org.mozilla.firefox",
            "zen",
            "librewolf",
            "vivaldi-stable",
            "microsoft-edge",
            "opera",
            "floorp",
            "waterfox",
        ):
            with self.subTest(cls=cls):
                self.assertTrue(bar.is_browser_class(cls))
        for cls in ("", "com.mitchellh.ghostty", "code", "org.gnome.Nautilus", "vesktop"):
            with self.subTest(cls=cls):
                self.assertFalse(bar.is_browser_class(cls))

    def test_edge_cases_never_produce_empty_label(self):
        self.assertEqual(bar.format_taskbar_title("Brave", "brave-browser"), "Brave")
        self.assertEqual(bar.format_taskbar_title("Mozilla Firefox", "firefox"), "Mozilla Firefox")
        self.assertEqual(bar.format_taskbar_title(": something", "firefox"), ": something")
        self.assertEqual(
            bar.format_taskbar_title(": something - Brave", "brave-browser"), ": something"
        )
        self.assertEqual(bar.format_taskbar_title("", "firefox"), "")
        self.assertEqual(bar.format_taskbar_title(None, "firefox"), "")
        for title in (" - Brave", ": x - Brave", "Brave - Brave"):
            with self.subTest(title=title):
                self.assertTrue(bar.format_taskbar_title(title, "brave-browser").strip())

    def test_non_browser_titles_are_unchanged(self):
        for title, cls in (
            ("notes: draft", "com.mitchellh.ghostty"),
            ("main.py - nvim: status", "nvim"),
            ("Report - LibreOffice Writer", "libreoffice-writer"),
            ("Song - Artist", "spotify"),
            ("Chat \u2014 Vesktop", "vesktop"),
        ):
            with self.subTest(title=title):
                self.assertEqual(bar.format_taskbar_title(title, cls), title)

    def test_cards_use_cleaned_title_and_preview_keeps_full_title(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertIn("card_label_text = format_taskbar_title(", src)
        self.assertIn(
            'title = (client.get("title") or client.get("class") or "Window").strip()', src
        )

    def test_card_max_width_caps_long_titles_and_keeps_short_ones(self):
        cap = bar.TASKBAR_CARD_MAX_OUTER_PX
        self.assertGreater(cap, 150)
        self.assertLess(cap, 600)
        plan = bar.compute_taskbar_card_layout([[(1400, True)], [], [], [], []], 1920, 80, 520)
        self.assertEqual(plan[0][0], (cap, False))
        plan = bar.compute_taskbar_card_layout([[(120, True), (900, False)]], 1920, 80, 520)
        self.assertEqual(plan[0], [(120.0, False), (cap, False)])

    def test_card_max_width_preserves_crowded_shrink_and_icon_only(self):
        # Crowded bars still shrink below the cap exactly as before.
        plan = bar.compute_taskbar_card_layout([[(600, True)] * 8], 1920, 80, 520)
        widths = [w for w, _io in plan[0]]
        self.assertTrue(all(w < bar.TASKBAR_CARD_MAX_OUTER_PX for w in widths), widths)
        plan = bar.compute_taskbar_card_layout([[(600, True)] * 20], 1920, 80, 520)
        self.assertTrue(all(io for _w, io in plan[0]))
        # Cards without icons keep labels at the floor instead of going icon-only.
        plan = bar.compute_taskbar_card_layout([[(600, False)] * 20], 1920, 80, 520)
        self.assertFalse(any(io for _w, io in plan[0]))



class TestSwayncWatcherCleanup(unittest.TestCase):
    """'swaync-client -swb' is stopped with the bar and dies with it (no PPID 1 orphans)."""

    WAIT = 10.0

    def setUp(self):
        bar._SWAYNC_STOP.clear()
        with bar._SWAYNC_LOCK:
            bar._SWAYNC_PROCS.clear()

    tearDown = setUp

    @staticmethod
    def _read_with_deadline(fd, timeout, until_newline=False):
        """Read from fd until EOF (or a newline), giving up after timeout seconds."""
        deadline = time.monotonic() + timeout
        data = b""
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not sel.select(remaining):
                    return data
                chunk = os.read(fd, 64)
                if not chunk:
                    return data
                data += chunk
                if not until_newline or b"\n" in data:
                    return data

    @staticmethod
    def _pidfd_exited(pidfd):
        with selectors.DefaultSelector() as sel:
            sel.register(pidfd, selectors.EVENT_READ)
            return bool(sel.select(0))

    @staticmethod
    def _ready_child(ignore_sigterm=False):
        """Start a child that writes one byte once it runs (after ignoring SIGTERM)."""
        setup = "signal.signal(signal.SIGTERM, signal.SIG_IGN); " if ignore_sigterm else ""
        code = (
            "import os, signal, sys, time; " + setup
            + "os.write(int(sys.argv[1]), b'r'); time.sleep(60)"
        )
        read_fd, write_fd = os.pipe()
        try:
            proc = subprocess.Popen(
                [sys.executable, "-c", code, str(write_fd)],
                stdout=subprocess.PIPE,
                pass_fds=(write_fd,),
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        return proc, read_fd

    def _await_ready(self, proc, read_fd):
        try:
            self.assertEqual(
                self._read_with_deadline(read_fd, self.WAIT), b"r",
                "child did not signal readiness",
            )
        finally:
            os.close(read_fd)
        self.assertIsNone(proc.poll(), "child exited before the test acted")

    @staticmethod
    def _cleanup(proc):
        if proc is None:
            return
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if proc.stdout is not None:
            proc.stdout.close()

    def test_shutdown_terminates_and_reaps_watcher(self):
        proc, read_fd = self._ready_child()
        try:
            self._await_ready(proc, read_fd)
            with bar._SWAYNC_LOCK:
                bar._SWAYNC_PROCS.add(proc)
            bar.stop_swaync_watchers()
            self.assertIsNotNone(proc.returncode, "watcher was not reaped")
            self.assertEqual(proc.returncode, -signal.SIGTERM)
            self.assertTrue(bar._SWAYNC_STOP.is_set())
            with bar._SWAYNC_LOCK:
                self.assertEqual(bar._SWAYNC_PROCS, set())
            # Stopping twice is harmless.
            bar.stop_swaync_watchers()
        finally:
            self._cleanup(proc)

    def test_stubborn_watcher_is_killed(self):
        proc, read_fd = self._ready_child(ignore_sigterm=True)
        try:
            # Only stop it once SIGTERM is ignored, so the kill path is what ends it.
            self._await_ready(proc, read_fd)
            bar.stop_child_process(proc, timeout=0.5)
            self.assertEqual(proc.returncode, -signal.SIGKILL)
        finally:
            self._cleanup(proc)

    def test_spawn_wires_pdeathsig_preexec(self):
        seen = {}

        class FakeProc:
            stdout = None

        def fake_popen(cmd, **kw):
            seen["cmd"] = cmd
            seen.update(kw)
            return FakeProc()

        proc = bar.spawn_swaync_watcher(popen=fake_popen)
        self.assertEqual(seen["cmd"], ["swaync-client", "-swb"])
        self.assertTrue(callable(seen.get("preexec_fn")))
        with bar._SWAYNC_LOCK:
            self.assertIn(proc, bar._SWAYNC_PROCS)
        self.assertEqual(bar.PR_SET_PDEATHSIG, 1)
        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertIn("libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))", src)
        self.assertIn("proc = spawn_swaync_watcher()", src)
        # Quit signals and the end of the main loop both stop the watcher.
        quit_body = src.split("def _on_quit_signal(self):")[1].split("return GLib.SOURCE_REMOVE")[0]
        self.assertIn("stop_swaync_watchers()", quit_body)
        self.assertGreaterEqual(src.count("stop_swaync_watchers()"), 3)

    @unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG is Linux-only")
    @unittest.skipUnless(hasattr(os, "pidfd_open"), "pidfd_open needs Linux 5.3+ and Python 3.9+")
    def test_watcher_dies_when_parent_is_killed(self):
        # A parent process starts a child with the preexec helper, prints the child's pid,
        # then waits. Killing the parent with SIGKILL must take the child down too.
        # The child reports readiness through a pipe, and its exit is observed through a
        # pidfd, so neither check depends on timing or on racing /proc lookups.
        parent_code = "\n".join([
            "import importlib.util, os, subprocess, sys, time",
            "spec = importlib.util.spec_from_file_location('bar', sys.argv[1])",
            "bar = importlib.util.module_from_spec(spec); spec.loader.exec_module(bar)",
            "ready = int(sys.argv[2])",
            "child = subprocess.Popen(",
            "    [sys.executable, '-c',",
            "     'import os, sys, time; os.write(int(sys.argv[1]), b\"r\"); time.sleep(60)',",
            "     str(ready)],",
            "    pass_fds=(ready,), preexec_fn=bar.child_die_with_parent())",
            "os.close(ready)",
            "print(child.pid, flush=True)",
            "time.sleep(60)",
        ])
        ready_r, ready_w = os.pipe()
        parent = None
        pidfd = None
        child_pid = None
        try:
            parent = subprocess.Popen(
                [sys.executable, "-c", parent_code, BAR_PY, str(ready_w)],
                stdout=subprocess.PIPE,
                pass_fds=(ready_w,),
            )
            os.close(ready_w)
            ready_w = None
            line = self._read_with_deadline(parent.stdout.fileno(), self.WAIT, until_newline=True)
            child_pid = int(line.strip())
            self.assertEqual(
                self._read_with_deadline(ready_r, self.WAIT), b"r",
                "child did not signal readiness",
            )
            pidfd = os.pidfd_open(child_pid)
            parent.kill()
            parent.wait(timeout=self.WAIT)
            with selectors.DefaultSelector() as sel:
                sel.register(pidfd, selectors.EVENT_READ)
                exited = bool(sel.select(self.WAIT))
            self.assertTrue(exited, "child survived its parent's SIGKILL")
        finally:
            if ready_w is not None:
                os.close(ready_w)
            os.close(ready_r)
            if parent is not None:
                if parent.poll() is None:
                    parent.kill()
                parent.wait()
                if parent.stdout is not None:
                    parent.stdout.close()
            # Only kill a child that is still running; once it has exited its pid may be reused.
            if pidfd is not None:
                if not TestSwayncWatcherCleanup._pidfd_exited(pidfd):
                    try:
                        signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                    except (OSError, AttributeError):
                        pass
                os.close(pidfd)
            elif child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except OSError:
                    pass



class TestSniTrayRecovery544(unittest.TestCase):
    """Tray icons survive a demiarch-bar restart (#544)."""

    def test_cache_symlink_and_malformed_json_are_refused(self):
        with tempfile.TemporaryDirectory(prefix="sni-544-cache-") as tmp:
            runtime = os.path.join(tmp, "run")
            os.makedirs(runtime, mode=0o700)
            old = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = runtime
            try:
                cache_dir = os.path.join(runtime, "demiarch")
                os.makedirs(cache_dir, mode=0o700)
                path = os.path.join(cache_dir, "sni-tray-items.json")
                target = os.path.join(tmp, "outside.json")
                with open(target, "w", encoding="utf-8") as fh:
                    json.dump({"items": [[":1.42", "/org/ayatana/NotificationItem/app"]]}, fh)
                os.symlink(target, path)
                self.assertEqual(bar.load_sni_tray_cache(path), [])
                os.unlink(path)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("{not json")
                self.assertEqual(bar.load_sni_tray_cache(path), [])
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(
                        {
                            "items": [
                                [":1.42", "/org/ayatana/NotificationItem/app"],
                                [1, "/StatusNotifierItem"],
                                ["", "/StatusNotifierItem"],
                                [":1.7", "relative"],
                                [":1.8", "/ok"],
                            ]
                        },
                        fh,
                    )
                self.assertEqual(
                    bar.load_sni_tray_cache(path),
                    [(":1.42", "/org/ayatana/NotificationItem/app"), (":1.8", "/ok")],
                )
                self.assertTrue(bar.save_sni_tray_cache([(":1.9", "/StatusNotifierItem")], path))
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                self.assertFalse(os.path.islink(path))
                self.assertEqual(
                    bar.load_sni_tray_cache(path), [(":1.9", "/StatusNotifierItem")]
                )
            finally:
                if old is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old

    def test_tray_recovery_across_bar_restart_on_private_bus(self):
        if not shutil.which("dbus-run-session"):
            self.skipTest("dbus-run-session not installed")
        with tempfile.TemporaryDirectory(prefix="sni-544-bus-") as tmp:
            runtime = os.path.join(tmp, "run")
            os.makedirs(runtime, mode=0o700)
            probe = os.path.join(tmp, "probe.py")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write(SNI_RECOVERY_PROBE)
            env = dict(
                os.environ,
                BAR_PY=BAR_PY,
                XDG_RUNTIME_DIR=runtime,
                HOME=os.path.join(tmp, "home"),
                PYTHONUNBUFFERED="1",
            )
            proc = subprocess.run(
                ["dbus-run-session", "--", sys.executable, probe],
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
            )
        lines = [
            ln for ln in proc.stdout.splitlines()
            if ln.startswith(("ok ", "FAIL ", "FAILURES"))
        ]
        print("\n".join(lines))
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-4000:])
        self.assertIn("FAILURES 0", proc.stdout)
        self.assertGreaterEqual(sum(1 for ln in lines if ln.startswith("ok ")), 4)


SNI_RECOVERY_PROBE = "\nimport ast\nimport json\nimport os\nimport sys\nimport textwrap\nimport time\nimport traceback\nimport importlib.util\n\nimport gi\ngi.require_version(\"Gio\", \"2.0\")\nfrom gi.repository import Gio, GLib\n\nBAR_PY = os.environ[\"BAR_PY\"]\nspec = importlib.util.spec_from_file_location(\"demiarch_bar\", BAR_PY)\nbar = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(bar)\nsrc = open(BAR_PY, encoding=\"utf-8\").read()\nsegment = None\nfor node in ast.walk(ast.parse(src)):\n    if isinstance(node, ast.ClassDef) and node.name == \"SniTrayHost\":\n        segment = ast.get_source_segment(src, node)\n        break\nns = dict(bar.__dict__)\nns.update(Gio=Gio, GLib=GLib)\nexec(textwrap.dedent(segment), ns)\nHost = ns[\"SniTrayHost\"]\n\nITEM_XML = \"\"\"\n<node>\n  <interface name=\"org.kde.StatusNotifierItem\">\n    <property name=\"Id\" type=\"s\" access=\"read\"/>\n    <property name=\"Title\" type=\"s\" access=\"read\"/>\n    <property name=\"Status\" type=\"s\" access=\"read\"/>\n  </interface>\n</node>\n\"\"\"\n\nfailures = []\n\n\ndef check(name, cond, detail=\"\"):\n    if cond:\n        print(\"ok \" + name, flush=True)\n    else:\n        print(\"FAIL \" + name + (\" \" + str(detail) if detail else \"\"), flush=True)\n        failures.append(name)\n\n\ndef pump(predicate, timeout=4.0):\n    ctx = GLib.MainContext.default()\n    deadline = time.time() + timeout\n    while time.time() < deadline:\n        while ctx.pending():\n            ctx.iteration(False)\n        if predicate():\n            return True\n        time.sleep(0.02)\n    while ctx.pending():\n        ctx.iteration(False)\n    return bool(predicate())\n\n\nclass App:\n    def __init__(self):\n        self.sni_items = {}\n        self.cfg = {}\n\n    def _rebuild_tray(self):\n        return False\n\n\ndef start_host():\n    host = Host(App())\n    pump(lambda: bool(host._reg_id), timeout=3.0)\n    return host\n\n\ndef stop_host(host):\n    if host._own_id:\n        Gio.bus_unown_name(host._own_id)\n        host._own_id = 0\n    if host._reg_id and host.conn:\n        try:\n            host.conn.unregister_object(host._reg_id)\n        except Exception:\n            pass\n        host._reg_id = 0\n    pump(lambda: False, timeout=0.2)\n\n\ndef connect():\n    return Gio.DBusConnection.new_for_address_sync(os.environ['DBUS_SESSION_BUS_ADDRESS'], Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)\n\n\ndef export_item(conn, path, item_id):\n    node = Gio.DBusNodeInfo.new_for_xml(ITEM_XML)\n    props = {\"Id\": item_id, \"Title\": item_id, \"Status\": \"Active\"}\n\n    def get_prop(_c, _s, _p, _i, name):\n        value = props.get(name)\n        if value is None:\n            return None\n        return GLib.Variant(\"s\", value)\n\n    return conn.register_object(path, node.interfaces[0], None, get_prop, None)\n\n\ndef own(conn, name):\n    Gio.bus_own_name_on_connection(conn, name, Gio.BusNameOwnerFlags.NONE, None, None)\n\n\ndef register(conn, raw_id):\n    done = {}\n\n    def _done(c, result):\n        try:\n            c.call_finish(result)\n            done[\"ok\"] = True\n        except GLib.Error as exc:\n            done[\"err\"] = str(exc)\n        done[\"finished\"] = True\n\n    conn.call(\n        \"org.kde.StatusNotifierWatcher\",\n        \"/StatusNotifierWatcher\",\n        \"org.kde.StatusNotifierWatcher\",\n        \"RegisterStatusNotifierItem\",\n        GLib.Variant(\"(s)\", (raw_id,)),\n        None,\n        Gio.DBusCallFlags.NONE,\n        3000,\n        None,\n        _done,\n    )\n    pump(lambda: done.get(\"finished\"), timeout=4.0)\n    return bool(done.get(\"ok\"))\n\n\ndef cache_path():\n    return os.path.join(os.environ[\"XDG_RUNTIME_DIR\"], \"demiarch\", \"sni-tray-items.json\")\n\n\ndef cache_items():\n    path = cache_path()\n    if not os.path.exists(path):\n        return []\n    with open(path, encoding=\"utf-8\") as fh:\n        return json.load(fh).get(\"items\", [])\n\n\ntry:\n    listener = connect()\n    seen = []\n    listener.signal_subscribe(\n        None,\n        \"org.kde.StatusNotifierWatcher\",\n        \"StatusNotifierHostRegistered\",\n        \"/StatusNotifierWatcher\",\n        None,\n        Gio.DBusSignalFlags.NONE,\n        lambda *_a: seen.append(True),\n    )\n    host = start_host()\n    check(\"watcher object registered\", bool(host._reg_id), host._reg_id)\n    check(\n        \"StatusNotifierHostRegistered emitted on acquire\",\n        pump(lambda: bool(seen)),\n        seen,\n    )\n    stop_host(host)\n\n    item = connect()\n    export_item(item, \"/StatusNotifierItem\", \"kde-item\")\n    own(item, \"org.kde.StatusNotifierItem-4242-1\")\n    host = start_host()\n    listed = \"org.kde.StatusNotifierItem-4242-1/StatusNotifierItem\"\n    check(\n        \"ListNames scan recovers org.kde.StatusNotifierItem-*\",\n        pump(lambda: listed in host.state.items),\n        host.state.registered_item_ids,\n    )\n    check(\n        \"ListNames scan does not add unrelated names\",\n        host.state.registered_item_ids == [listed],\n        host.state.registered_item_ids,\n    )\n    stop_host(host)\n\n    ayatana = connect()\n    apath = \"/org/ayatana/NotificationItem/app\"\n    export_item(ayatana, apath, \"ayatana-app\")\n    unique = ayatana.get_unique_name()\n    host = start_host()\n    check(\"ayatana item registers\", register(ayatana, apath))\n    key = f\"{unique}{apath}\"\n    check(\n        \"ayatana item tracked\",\n        pump(lambda: key in host.state.items),\n        host.state.registered_item_ids,\n    )\n    check(\n        \"ayatana pair persisted to runtime cache\",\n        pump(lambda: [unique, apath] in cache_items()),\n        cache_items(),\n    )\n    cached = cache_items()\n    cached.append([\":1.99999\", \"/StatusNotifierItem\"])\n    cached.append([\":1.88888\", \"/org/ayatana/NotificationItem/gone\"])\n    bar.save_sni_tray_cache([tuple(x) for x in cached])\n    stop_host(host)\n\n    restarted = start_host()\n    check(\n        \"cached :1.* Ayatana item recovered after restart\",\n        pump(lambda: key in restarted.state.items),\n        restarted.state.registered_item_ids,\n    )\n    check(\n        \"recovered tray has the live Ayatana item once\",\n        restarted.state.registered_item_ids.count(key) == 1,\n        restarted.state.registered_item_ids,\n    )\n    check(\n        \"dead cached entries pruned\",\n        pump(\n            lambda: [\":1.99999\", \"/StatusNotifierItem\"] not in cache_items()\n            and [\":1.88888\", \"/org/ayatana/NotificationItem/gone\"] not in cache_items()\n        ),\n        cache_items(),\n    )\n    check(\"live cached pair kept\", [unique, apath] in cache_items(), cache_items())\n\n    ayatana.close_sync(None)\n    check(\n        \"NameOwnerChanged removes recovered item when app exits\",\n        pump(lambda: key not in restarted.state.items),\n        restarted.state.registered_item_ids,\n    )\n    check(\n        \"cache drops recovered item after app exits\",\n        pump(lambda: [unique, apath] not in cache_items()),\n        cache_items(),\n    )\n    stop_host(restarted)\n\n    item.close_sync(None)\n    pump(lambda: False, timeout=0.3)\n    shared = connect()\n    export_item(shared, \"/StatusNotifierItem\", \"shared-app\")\n    own(shared, \"org.kde.StatusNotifierItem-77-1\")\n    shared_unique = shared.get_unique_name()\n    bar.save_sni_tray_cache([(shared_unique, \"/StatusNotifierItem\")])\n    restarted = start_host()\n    register(shared, \"org.kde.StatusNotifierItem-77-1\")\n\n    def settled():\n        return len(restarted.state.registered_item_ids) >= 1 and not restarted._pending_cache\n\n    pump(settled, timeout=4.0)\n    pump(lambda: False, timeout=0.4)\n    ids = restarted.state.registered_item_ids\n    check(\"deduplicated recovered item\", len(ids) == 1, ids)\n    stop_host(restarted)\nexcept Exception:\n    traceback.print_exc()\n    failures.append(\"exception\")\nfinally:\n    print(\"FAILURES %d\" % len(failures), flush=True)\n    os._exit(1 if failures else 0)\n"

if __name__ == "__main__":
    unittest.main(verbosity=2)

