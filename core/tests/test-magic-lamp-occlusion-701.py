#!/usr/bin/env python3
"""Magic-lamp capture skips a window covered by windows stacked above it (#701)."""

import importlib.machinery
import importlib.util
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAGIC_LAMP_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "magic-lamp.py")


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp_occlusion_701", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


ml = load_magic_lamp()


def client(address, x, y, w=800, h=560, *, ws=5, monitor=1, floating=True, pinned=False,
           fullscreen=0, focus=1, mapped=True, hidden=False, tags=None):
    return {
        "address": address,
        "mapped": mapped,
        "hidden": hidden,
        "at": [x, y],
        "size": [w, h],
        "workspace": {"id": ws, "name": str(ws)},
        "monitor": monitor,
        "floating": floating,
        "pinned": pinned,
        "fullscreen": fullscreen,
        "fullscreenClient": fullscreen,
        "focusHistoryID": focus,
        "tags": tags or [],
    }


class OcclusionTests(unittest.TestCase):
    def test_covered_by_windows_stacked_above(self):
        clients = [
            client("0xa", 300, 180, focus=2),
            client("0xb", 520, 300, focus=1),
            client("0xc", 740, 420, focus=0),
        ]
        self.assertTrue(ml.window_is_occluded("0xa", clients))

    def test_uncovered_top_window(self):
        clients = [
            client("0xa", 300, 180, focus=2),
            client("0xb", 520, 300, focus=1),
            client("0xc", 740, 420, focus=0),
        ]
        self.assertFalse(ml.window_is_occluded("0xc", clients))

    def test_overlap_with_window_behind_is_not_occlusion(self):
        clients = [
            client("0xa", 300, 180, focus=2),
            client("0xb", 520, 300, focus=0),
        ]
        self.assertFalse(ml.window_is_occluded("0xb", clients))
        self.assertTrue(ml.window_is_occluded("0xa", clients))

    def test_other_workspace_does_not_occlude(self):
        clients = [
            client("0xa", 300, 180, ws=5, focus=1),
            client("0xb", 320, 200, ws=6, focus=0),
        ]
        self.assertFalse(ml.window_is_occluded("0xa", clients))

    def test_partial_overlap_counts(self):
        clients = [
            client("0xa", 0, 0, 400, 400, focus=1),
            client("0xb", 390, 390, 200, 200, focus=0),
        ]
        self.assertTrue(ml.window_is_occluded("0xa", clients))

    def test_no_overlap_is_uncovered(self):
        clients = [
            client("0xa", 0, 0, 200, 200, focus=1),
            client("0xb", 400, 400, 200, 200, focus=0),
        ]
        self.assertFalse(ml.window_is_occluded("0xa", clients))

    def test_focused_back_window_still_covered(self):
        # Focusing a floating window does not raise it.
        clients = [
            client("0xa", 300, 180, focus=0),
            client("0xb", 520, 300, focus=2),
            client("0xc", 740, 420, focus=1),
        ]
        self.assertTrue(ml.window_is_occluded("0xa", clients))

    def test_pinned_window_above_floating(self):
        clients = [
            client("0xa", 100, 100, focus=0),
            client("0xp", 150, 150, pinned=True, ws=2, focus=1),
        ]
        self.assertTrue(ml.window_is_occluded("0xa", clients))
        self.assertFalse(ml.window_is_occluded("0xp", clients))

    def test_hidden_and_minimized_windows_ignored(self):
        clients = [
            client("0xa", 100, 100, focus=1),
            client("0xh", 120, 120, hidden=True, focus=0),
            client("0xm", 140, 140, tags=["demiarch-minimized"], focus=2),
        ]
        self.assertFalse(ml.window_is_occluded("0xa", clients))

    def test_other_monitor_ignored(self):
        clients = [
            client("0xa", 100, 100, monitor=1, focus=1),
            client("0xb", 100, 100, monitor=2, focus=0),
        ]
        self.assertFalse(ml.window_is_occluded("0xa", clients))


class CapturePathTests(unittest.TestCase):
    def _args(self):
        return ml.argparse.Namespace(
            address="0xa", rect="300,180,800,560", output=None, force=False,
            dry_run=False, json=False,
        ) if hasattr(ml, "argparse") else None

    def test_occluded_capture_skips_grim_and_fails(self):
        clients = [
            client("0xa", 300, 180, focus=0),
            client("0xc", 740, 420, focus=1),
        ]
        args = mock.Mock(address="0xa", rect="300,180,800,560", output=None,
                         force=True, dry_run=False, json=False, title_bar_height=0)
        with mock.patch.object(ml, "load_config", return_value={"enabled": True}), \
             mock.patch.object(ml, "_hyprctl_json", return_value=clients), \
             mock.patch.object(ml, "capture_window_frame") as capture, \
             mock.patch.object(ml, "clear_frame_cache") as clear, \
             mock.patch.object(ml, "record_last_action") as record:
            rc = ml.cmd_capture(args)
        self.assertEqual(rc, 1)
        capture.assert_not_called()
        clear.assert_called_once()
        self.assertEqual(record.call_args.kwargs.get("reason") or record.call_args[1].get("reason"), "occluded")

    def test_uncovered_capture_still_uses_region_grab(self):
        clients = [
            client("0xa", 300, 180, focus=1),
            client("0xc", 740, 420, focus=0),
        ]
        # 0xa is above 0xc? list order: later is above, so 0xc is above 0xa and overlaps.
        clients = [
            client("0xc", 2000, 2000, focus=0),
            client("0xa", 300, 180, focus=1),
        ]
        args = mock.Mock(address="0xa", rect="300,180,800,560", output=None,
                         force=True, dry_run=False, json=False, title_bar_height=0)
        with mock.patch.object(ml, "load_config", return_value={"enabled": True, "capture_timeout_ms": 1000}), \
             mock.patch.object(ml, "_hyprctl_json", return_value=clients), \
             mock.patch.object(ml, "capture_window_frame", return_value=(True, "/tmp/frame.png", "grim")) as capture, \
             mock.patch.object(ml, "record_last_action"):
            rc = ml.cmd_capture(args)
        self.assertEqual(rc, 0)
        capture.assert_called_once()


if __name__ == "__main__":
    unittest.main()
