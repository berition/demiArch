#!/usr/bin/env python3
"""Magic-lamp drops captures taken while a window changed, and closes overlays whose window is gone (#598)."""

import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAGIC_LAMP_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "magic-lamp.py")


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp_steam_598", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


ml = load_magic_lamp()


def client(address="0x5ea3", x=100, y=80, w=1100, h=700, *, mapped=True, hidden=False):
    return {
        "address": address,
        "mapped": mapped,
        "hidden": hidden,
        "at": [x, y],
        "size": [w, h],
        "workspace": {"id": 2, "name": "2"},
        "monitor": 0,
        "floating": True,
        "focusHistoryID": 0,
        "xwayland": True,
        "class": "steam",
        "tags": [],
    }


def state(**kw):
    return ml.window_capture_state("0x5ea3", [client(**kw)])


class CaptureStateTests(unittest.TestCase):
    def test_unchanged_window(self):
        self.assertIsNone(ml.capture_state_changed(state(), state()))

    def test_rounding_within_tolerance(self):
        self.assertIsNone(ml.capture_state_changed(state(), state(w=1101)))

    def test_resized_during_capture(self):
        self.assertEqual(ml.capture_state_changed(state(), state(w=640, h=480)), "window_geometry_changed")

    def test_moved_during_capture(self):
        self.assertEqual(ml.capture_state_changed(state(), state(x=400)), "window_geometry_changed")

    def test_unmapped_during_capture(self):
        self.assertEqual(ml.capture_state_changed(state(), state(mapped=False)), "window_unmapped")

    def test_hidden_during_capture(self):
        self.assertEqual(ml.capture_state_changed(state(), state(hidden=True)), "window_unmapped")

    def test_destroyed_during_capture(self):
        self.assertEqual(ml.capture_state_changed(state(), ml.window_capture_state("0x5ea3", [])), "window_gone")

    def test_unknown_clients_never_count(self):
        self.assertIsNone(ml.capture_state_changed(state(), ml.window_capture_state("0x5ea3", None)))
        self.assertIsNone(ml.capture_state_changed(None, state(mapped=False)))


class OverlayLostTests(unittest.TestCase):
    def test_present_window_keeps_overlay(self):
        self.assertFalse(ml.overlay_window_lost("minimize", state()))
        self.assertFalse(ml.overlay_window_lost("restore", state()))

    def test_destroyed_window_closes_both_directions(self):
        gone = ml.window_capture_state("0x5ea3", [client(address="0x07e4")])
        self.assertTrue(ml.overlay_window_lost("minimize", gone))
        self.assertTrue(ml.overlay_window_lost("restore", gone))

    def test_unmapped_closes_restore_only(self):
        # Minimize hides the window itself, so only restore treats an unmap as lost.
        self.assertTrue(ml.overlay_window_lost("restore", state(mapped=False)))
        self.assertFalse(ml.overlay_window_lost("minimize", state(mapped=False)))

    def test_unknown_clients_keep_overlay(self):
        self.assertFalse(ml.overlay_window_lost("restore", None))


class CaptureCommandTests(unittest.TestCase):
    def run_capture(self, sequence, output=None):
        args = mock.Mock(address="0x5ea3", rect="100,80,1100,700", output=output,
                         force=True, dry_run=False, json=False)
        calls = iter(sequence)

        def fake_hyprctl(cmd, timeout=0.35):
            if cmd == ["clients"]:
                return next(calls)
            return None

        with tempfile.TemporaryDirectory() as tmp:
            frame = os.path.join(tmp, "frame.png")

            def fake_capture(address, rect, **kw):
                with open(frame, "wb") as fh:
                    fh.write(b"png")
                return True, frame, "grim"

            with mock.patch.object(ml, "load_config", return_value={"enabled": True, "capture_timeout_ms": 1000}), \
                 mock.patch.object(ml, "_hyprctl_json", side_effect=fake_hyprctl), \
                 mock.patch.object(ml, "capture_is_occluded", return_value=False), \
                 mock.patch.object(ml, "capture_window_frame", side_effect=fake_capture), \
                 mock.patch.object(ml, "clear_frame_cache") as clear, \
                 mock.patch.object(ml, "record_last_action") as record:
                rc = ml.cmd_capture(args)
            exists = os.path.exists(frame)
        reason = record.call_args.kwargs.get("reason")
        return rc, clear.called, exists, reason

    def test_stable_window_capture_succeeds(self):
        rc, cleared, _, reason = self.run_capture([[client()], [client()]])
        self.assertEqual(rc, 0)
        self.assertFalse(cleared)
        self.assertIsNone(reason)

    def test_resize_during_capture_falls_back(self):
        rc, cleared, _, reason = self.run_capture([[client()], [client(w=700, h=500)]])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_geometry_changed")

    def test_unmap_during_capture_falls_back(self):
        rc, cleared, _, reason = self.run_capture([[client()], [client(mapped=False)]])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_unmapped")

    def test_destroy_during_capture_falls_back(self):
        rc, cleared, _, reason = self.run_capture([[client()], []])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_gone")

    def test_explicit_output_removed_when_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.png")
            rc, _, exists, _ = self.run_capture([[client()], [client(w=700)]], output=out)
        self.assertEqual(rc, 1)
        self.assertFalse(exists)


if __name__ == "__main__":
    unittest.main()
