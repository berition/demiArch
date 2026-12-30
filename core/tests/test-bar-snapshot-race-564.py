#!/usr/bin/env python3
"""Bar keeps the workspace from a newer workspace event over an older snapshot (demiArch #564).

Restoring a maximized or tiled window re-applies its fullscreen or tiled state and removes
its minimized tag just before focusing it. Those events make the bar fetch a snapshot, which
reads monitors first. The focus then switches workspace and workspacev2 updates the bar, and
the older snapshot used to overwrite that with the workspace the user restored from.

  python3 core/tests/test-bar-snapshot-race-564.py
"""
import importlib.util
import os
import sys
import types
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
BAR_PY = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "demiarch-bar.py")


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()
APP = bar.run_bar_daemon.__code__  # nested class methods are looked up on a stand-in below


def nested_method(name):
    """Compile one method of the daemon's DemiArchBarApp without starting GTK."""
    stack = [APP]
    while stack:
        code = stack.pop()
        for const in code.co_consts:
            if isinstance(const, types.CodeType):
                if const.co_name == name:
                    glib = types.SimpleNamespace(SOURCE_REMOVE=False)
                    closure = tuple(types.CellType(glib) for _ in const.co_freevars) or None
                    return types.FunctionType(const, vars(bar), closure=closure)
                stack.append(const)
    raise LookupError(name)


FETCH = nested_method("_fetch_hyprland_snapshot_bg")
APPLY = nested_method("_apply_hyprland_snapshot")


def monitors(ws):
    return [{"name": "DP-1", "focused": True, "activeWorkspace": {"id": ws, "name": str(ws)}}]


class FakeBar:
    _apply_hyprland_snapshot = APPLY
    _fetch_hyprland_snapshot_bg = FETCH

    def __init__(self):
        self.hypr = bar.HyprlandState()
        self.hypr.focused_monitor = "DP-1"
        self.hypr.apply_snapshot(monitors=monitors(2))
        self._hypr_snapshot_retried = False
        self.refreshes = 0
        self.live_ws = 2

    def _refresh_hyprland_snapshot(self):
        self.refreshes += 1

    def _refresh_top_left(self):
        pass

    def _rebuild_workspaces(self):
        pass

    def active(self):
        return self.hypr.active_workspace_by_monitor.get("DP-1")


class SnapshotRace564(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBar()
        self.queries = []
        self.clients = [{"address": "0xb", "workspace": {"id": 1}, "fullscreen": 1}]

        def hyprctl_json(args, timeout=2.0):
            self.queries.append(args[0])
            if args[0] == "monitors":
                return monitors(self.fake.live_ws)
            if args[0] == "clients":
                return list(self.clients)
            return {"address": "0xb"}

        self.saved = bar.hyprctl_json
        bar.hyprctl_json = hyprctl_json

    def tearDown(self):
        bar.hyprctl_json = self.saved

    def restore_race(self, change_event):
        # Restore re-applies maximized/tiled state: the bar starts a snapshot.
        self.fake.hypr.apply_event(change_event)
        snapshot = self.fake._fetch_hyprland_snapshot_bg()
        # The final focus switches to the window's workspace.
        self.fake.live_ws = 1
        self.fake.hypr.apply_event("workspace>>1")
        self.fake.hypr.apply_event("workspacev2>>1,1")
        self.assertEqual(self.fake.active(), 1)
        self.fake._apply_hyprland_snapshot(snapshot)

    def test_maximized_restore_keeps_new_workspace(self):
        self.restore_race("fullscreen>>1")
        self.assertEqual(self.fake.active(), 1)
        self.assertEqual(self.fake.hypr.clients, self.clients)
        self.assertEqual(self.fake.hypr.active_window_address, "0xb")
        self.assertEqual(self.fake.refreshes, 1)

    def test_tiled_restore_keeps_new_workspace(self):
        self.restore_race("changefloatingmode>>b,0")
        self.assertEqual(self.fake.active(), 1)
        self.assertEqual(self.fake.refreshes, 1)

    def test_tag_change_restore_keeps_new_workspace(self):
        self.restore_race("changetags>>b")
        self.assertEqual(self.fake.active(), 1)

    def test_retry_is_bounded_and_fresh_snapshot_applies(self):
        self.restore_race("fullscreen>>1")
        # The retry also races with another workspace event: no second retry.
        snapshot = self.fake._fetch_hyprland_snapshot_bg()
        self.fake.hypr.apply_event("workspacev2>>3,3")
        self.fake._apply_hyprland_snapshot(snapshot)
        self.assertEqual(self.fake.active(), 3)
        self.assertEqual(self.fake.refreshes, 1)
        # A snapshot fetched with no workspace event in between applies normally.
        self.fake.live_ws = 3
        snapshot = self.fake._fetch_hyprland_snapshot_bg()
        self.fake._apply_hyprland_snapshot(snapshot)
        self.assertEqual(self.fake.active(), 3)
        self.assertFalse(self.fake._hypr_snapshot_retried)

    def test_snapshot_without_events_updates_workspace(self):
        self.fake.live_ws = 4
        snapshot = self.fake._fetch_hyprland_snapshot_bg()
        self.fake._apply_hyprland_snapshot(snapshot)
        self.assertEqual(self.fake.active(), 4)
        self.assertEqual(self.fake.refreshes, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
