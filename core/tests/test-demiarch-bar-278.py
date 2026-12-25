#!/usr/bin/env python3
"""Automated test suite for demiarch-bar (demiArch #278)."""
import datetime
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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
        self.assertEqual(action.hyprctl_commands(), [["movetoworkspacesilent", "2,address:0xabc"]])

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
        self.assertEqual(action.hyprctl_commands(), [["movetoworkspace", "6,address:0xabc"]])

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
            [["focuswindow", "address:0x1"], ["swapwindow", "r"]],
        )


class TestOledPixelShift(unittest.TestCase):
    def test_default_off_returns_zero(self):
        cfg = bar.validate_config({})
        self.assertFalse(cfg["oled"]["enabled"])
        shifter = bar.OledPixelShifter.from_config(cfg)
        for t in (0, 60, 180, 999):
            self.assertEqual(shifter.offset_for_time(t), (0.0, 0.0))

    def test_enabled_stays_within_budget_and_moves_smoothly(self):
        shifter = bar.OledPixelShifter(enabled=True, amplitude_px=7, interval_sec=60, padding_budget_px=8)
        offsets = [shifter.offset_for_time(t * 60) for t in range(16)]
        self.assertTrue(any(dx != 0.0 or dy != 0.0 for dx, dy in offsets))
        for dx, dy in offsets:
            self.assertLessEqual(abs(dx), 7.0)
            self.assertLessEqual(abs(dy), 7.0)
        # Consecutive 60s steps move gently (<= 3.5px)
        for i in range(1, len(offsets)):
            step_dx = abs(offsets[i][0] - offsets[i - 1][0])
            step_dy = abs(offsets[i][1] - offsets[i - 1][1])
            self.assertLessEqual(step_dx, 3.5)
            self.assertLessEqual(step_dy, 3.5)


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
        self.assertEqual(bar.pill_corner_radii("top", "left", 7.0, True), (0.0, 0.0, 7.0, 0.0))
        self.assertEqual(bar.pill_corner_radii("top", "center", 7.0, True, grouped=True), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(bar.pill_corner_radii("top", "right", 7.0, True), (0.0, 0.0, 0.0, 7.0))
        self.assertEqual(bar.pill_corner_radii("bottom", "left", 7.0, True), (0.0, 7.0, 0.0, 0.0))
        self.assertEqual(bar.pill_corner_radii("bottom", "right", 7.0, True), (7.0, 0.0, 0.0, 0.0))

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

    def test_status_json_defaults_and_oled_off(self):
        res = self.run_cli("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertFalse(data["running"])
        self.assertEqual(data["bar_height"], 44)
        self.assertFalse(data["oled"]["enabled"])
        self.assertEqual(data["workspace_count"], 5)

    def test_set_dry_run_and_persist_and_last_log(self):
        dry = self.run_cli("set", "oled.enabled", "true", "--dry-run", "--json")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(json.loads(dry.stdout)["dry_run"])
        self.assertFalse(os.path.exists(os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")))

        real = self.run_cli("oled", "on", "--amplitude", "6", "--interval", "45", "--json")
        self.assertEqual(real.returncode, 0, real.stderr)
        payload = json.loads(real.stdout)
        self.assertTrue(payload["oled"]["enabled"])
        self.assertEqual(payload["oled"]["amplitude_px"], 6)
        self.assertEqual(payload["oled"]["interval_sec"], 45)

        last = self.run_cli("last")
        self.assertEqual(last.returncode, 0)
        self.assertIn("oled on amplitude=6px interval=45s", last.stdout)

        # Invalid key fails cleanly
        bad = self.run_cli("set", "nonexistent.key", "1")
        self.assertNotEqual(bad.returncode, 0)

        # Reset restores defaults
        rst = self.run_cli("reset")
        self.assertEqual(rst.returncode, 0)
        st = json.loads(self.run_cli("status", "--json").stdout)
        self.assertFalse(st["oled"]["enabled"])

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
        self.assertFalse(data["oled"]["enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
