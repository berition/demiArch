#!/usr/bin/env python3
"""Magic-lamp Steam/XWayland guards, stale-frame validation, and trace logging (#598)."""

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


def client(
    address="0x5ea3",
    x=100,
    y=80,
    w=1100,
    h=700,
    *,
    mapped=True,
    hidden=False,
    cls="steam",
    initial_class="",
    pid=4242,
    xwayland=True,
):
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
        "xwayland": xwayland,
        "class": cls,
        "initialClass": initial_class or cls,
        "pid": pid,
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


class SteamExclusionTests(unittest.TestCase):
    def test_steam_classes_excluded(self):
        self.assertEqual(ml.window_excluded_reason(state(cls="steam"), {}), "excluded_steam_window")
        self.assertEqual(ml.window_excluded_reason(state(cls="Steam"), {}), "excluded_steam_window")
        self.assertEqual(ml.window_excluded_reason(state(cls="steamwebhelper"), {}), "excluded_steam_window")
        self.assertEqual(
            ml.window_excluded_reason(state(cls="", initial_class="steam"), {}),
            "excluded_steam_window",
        )

    def test_other_windows_not_excluded(self):
        self.assertIsNone(ml.window_excluded_reason(state(cls="firefox", xwayland=False), {}))
        self.assertIsNone(ml.window_excluded_reason(state(cls="vesktop", xwayland=True), {}))

    def test_env_override_allows_steam(self):
        self.assertIsNone(
            ml.window_excluded_reason(state(cls="steam"), {ml.ALLOW_STEAM_ENV: "1"})
        )


class CaptureRectMatchTests(unittest.TestCase):
    def test_border_expansion_and_clamping_allowed(self):
        win = ml.Rect(100, 80, 1100, 700)
        expanded = ml.Rect(94, 74, 1112, 712)
        clamped = ml.Rect(100, 80, 900, 650)
        self.assertTrue(ml.capture_rect_matches_window(expanded, win))
        self.assertTrue(ml.capture_rect_matches_window(clamped, win))

    def test_moved_or_shrunk_window_rejected(self):
        win = ml.Rect(300, 80, 1100, 700)
        stale_rect = ml.Rect(100, 80, 1100, 700)
        self.assertFalse(ml.capture_rect_matches_window(stale_rect, win))

        shrunk = ml.Rect(100, 80, 600, 400)
        self.assertFalse(ml.capture_rect_matches_window(stale_rect, shrunk))


class CachedFrameValidationTests(unittest.TestCase):
    def _meta(self, *, w=1100, h=700, cw=1112, ch=712, cls="firefox", pid=4242):
        return {
            "address": "0x5ea3",
            "class": cls,
            "pid": pid,
            "window_rect": {"x": 100.0, "y": 80.0, "w": float(w), "h": float(h)},
            "capture_rect": {"x": 94.0, "y": 74.0, "w": float(cw), "h": float(ch)},
        }

    def test_matching_meta_passes(self):
        src = ml.Rect(94, 74, 1113, 712)
        self.assertIsNone(ml.validate_cached_frame(self._meta(), src, state(cls="firefox")))

    def test_detects_pid_and_class_reuse(self):
        src = ml.Rect(94, 74, 1112, 712)
        self.assertEqual(
            ml.validate_cached_frame(self._meta(), src, state(cls="firefox", pid=9999)),
            "stale_frame_pid",
        )
        self.assertEqual(
            ml.validate_cached_frame(self._meta(), src, state(cls="ghostty", pid=4242)),
            "stale_frame_class",
        )

    def test_detects_window_and_source_resize(self):
        src = ml.Rect(94, 74, 1112, 712)
        self.assertEqual(
            ml.validate_cached_frame(self._meta(), src, state(cls="firefox", w=800, h=600)),
            "window_size_changed",
        )
        self.assertEqual(
            ml.validate_cached_frame(self._meta(), ml.Rect(94, 74, 812, 612), state(cls="firefox")),
            "source_size_changed",
        )

    def test_tiled_and_maximized_hidden_resize_allowed_when_source_matches(self):
        src = ml.Rect(94, 74, 1112, 712)
        # minimize.sh floats tiled windows and un-maximizes maximized windows while hidden,
        # so live_state's rect differs from window_rect even though source_rect still matches.
        tiled_meta = dict(self._meta(cls="vesktop"), floating=False, fullscreen=0)
        self.assertIsNone(
            ml.validate_cached_frame(tiled_meta, src, state(cls="vesktop", w=800, h=600))
        )
        max_meta = dict(self._meta(cls="spotify"), floating=True, fullscreen=1)
        self.assertIsNone(
            ml.validate_cached_frame(max_meta, src, state(cls="spotify", w=800, h=600))
        )
        # A genuine source_rect mismatch is still rejected for tiled/maximized windows.
        self.assertEqual(
            ml.validate_cached_frame(tiled_meta, ml.Rect(94, 74, 812, 612), state(cls="vesktop", w=800, h=600)),
            "source_size_changed",
        )

    def test_meta_roundtrip_and_clear_cache_removes_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(ml, "frames_cache_dir", return_value=tmp):
                png = ml.cached_frame_path("0x5ea3")
                with open(png, "wb") as fh:
                    fh.write(b"png")
                self.assertTrue(
                    ml.write_frame_meta(
                        "0x5ea3",
                        capture_rect=ml.Rect(94, 74, 1112, 712),
                        state=state(cls="firefox"),
                        method="grim",
                    )
                )
                meta = ml.read_frame_meta("0x5ea3")
                self.assertEqual(meta["class"], "firefox")
                self.assertEqual(meta["pid"], 4242)
                self.assertTrue(os.path.isfile(ml.cached_frame_meta_path("0x5ea3")))

                removed = ml.clear_frame_cache(address="0x5ea3")
                self.assertEqual(removed, 1)
                self.assertFalse(os.path.exists(png))
                self.assertFalse(os.path.exists(ml.cached_frame_meta_path("0x5ea3")))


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

    def test_restore_geometry_change_closes_overlay(self):
        init = ml.Rect(100, 80, 1100, 700)
        self.assertFalse(ml.overlay_window_lost("restore", state(w=1101), initial_rect=init))
        self.assertTrue(ml.overlay_window_lost("restore", state(w=900), initial_rect=init))
        self.assertFalse(ml.overlay_window_lost("minimize", state(w=900), initial_rect=init))

    def test_unknown_clients_keep_overlay(self):
        self.assertFalse(ml.overlay_window_lost("restore", None))


class CaptureCommandTests(unittest.TestCase):
    def run_capture(self, sequence, output=None, *, force=True, rect="100,80,1100,700"):
        args = mock.Mock(
            address="0x5ea3",
            title_bar_height=0,
            rect=rect,
            output=output,
            force=force,
            dry_run=False,
            json=False,
        )
        calls = iter(sequence)

        def fake_hyprctl(cmd, timeout=0.35):
            if cmd == ["clients"]:
                return next(calls)
            return None

        with tempfile.TemporaryDirectory() as tmp:
            frame = os.path.join(tmp, "frame.png")

            def fake_capture(address, rect_arg, **kw):
                with open(frame, "wb") as fh:
                    fh.write(b"png")
                return True, frame, "grim"

            with mock.patch.object(ml, "load_config", return_value={"enabled": True, "capture_timeout_ms": 1000}),                  mock.patch.object(ml, "_hyprctl_json", side_effect=fake_hyprctl),                  mock.patch.object(ml, "capture_is_occluded", return_value=False),                  mock.patch.object(ml, "capture_window_frame", side_effect=fake_capture) as cap_mock,                  mock.patch.object(ml, "write_frame_meta"),                  mock.patch.object(ml, "clear_frame_cache") as clear,                  mock.patch.object(ml, "record_last_action") as record:
                rc = ml.cmd_capture(args)
            exists = os.path.exists(frame)
        reason = record.call_args.kwargs.get("reason")
        return rc, clear.called, exists, reason, cap_mock.called

    def test_stable_window_capture_succeeds(self):
        rc, cleared, _, reason, grabbed = self.run_capture([[client()], [client()]])
        self.assertEqual(rc, 0)
        self.assertFalse(cleared)
        self.assertIsNone(reason)
        self.assertTrue(grabbed)

    def test_steam_capture_skipped_without_force(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ml.ALLOW_STEAM_ENV, None)
            rc, cleared, _, reason, grabbed = self.run_capture([[client(cls="steam")]], force=False)
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "excluded_steam_window")
        self.assertFalse(grabbed)

    def test_stale_capture_rect_rejected_before_grim(self):
        rc, cleared, _, reason, grabbed = self.run_capture(
            [[client(cls="firefox", x=500, y=80, w=1100, h=700)]],
            force=False,
            rect="100,80,1100,700",
        )
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "capture_rect_mismatch")
        self.assertFalse(grabbed)

    def test_unmapped_before_capture_skips_grim(self):
        rc, cleared, _, reason, grabbed = self.run_capture([[client(cls="firefox", mapped=False)]], force=False)
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_unmapped")
        self.assertFalse(grabbed)

    def test_resize_during_capture_falls_back(self):
        rc, cleared, _, reason, _ = self.run_capture([[client()], [client(w=700, h=500)]])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_geometry_changed")

    def test_unmap_during_capture_falls_back(self):
        rc, cleared, _, reason, _ = self.run_capture([[client()], [client(mapped=False)]])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_unmapped")

    def test_destroy_during_capture_falls_back(self):
        rc, cleared, _, reason, _ = self.run_capture([[client()], []])
        self.assertEqual(rc, 1)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_gone")

    def test_explicit_output_removed_when_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.png")
            rc, _, exists, _, _ = self.run_capture([[client()], [client(w=700)]], output=out)
        self.assertEqual(rc, 1)
        self.assertFalse(exists)


class AnimateGuardsTests(unittest.TestCase):
    def _run_animate(self, direction, clients, meta=None, *, source_rect=None):
        src = source_rect or ml.Rect(100, 80, 1100, 700)
        args = mock.Mock(
            direction=direction,
            address="0x5ea3",
            source=f"{int(src.x)},{int(src.y)},{int(src.w)},{int(src.h)}",
            target="400,1040,120,36",
            workspace=2,
            monitor="DP-1",
            image=None,
            dry_run=False,
            json=False,
            border_pads=None,
            outer_rounding=0.0,
            rounding_power=2.0,
            corner_clip=None,
            ready_file=None,
            done_file=None,
            hold_file=None,
            hold_timeout_ms=1000,
            hold_settle_ms=120,
            renderer="auto",
        )
        plan = {
            "ok": True,
            "address": "0x5ea3",
            "direction": direction,
            "source": src,
            "target": ml.Rect(400, 1040, 120, 36),
            "bounds": ml.Rect(0, 0, 1920, 1080),
            "monitor": "DP-1",
            "workspace": 2,
            "pill_source": "explicit",
            "edge": "bottom",
            "duration_ms": 350,
            "fps": 60,
            "frame_count": 21,
            "slices": 24,
            "curve": "ease_in_out_cubic",
            "style": "classic",
            "image_path": "/tmp/fake-0x5ea3.png",
        }
        with mock.patch.object(ml, "load_config", return_value={"enabled": True, "borders": True, "cache_frames": True}),              mock.patch.object(ml, "plan_animation", return_value=plan),              mock.patch.object(ml, "_hyprctl_json", return_value=clients),              mock.patch.object(ml, "read_frame_meta", return_value=meta),              mock.patch.object(ml, "clear_frame_cache") as clear,              mock.patch.object(ml, "play_gtk_overlay", return_value=(True, "played")) as play,              mock.patch.object(ml, "record_last_action") as record:
            rc = ml.cmd_animate(args)
        reason = record.call_args.kwargs.get("reason")
        return rc, play.called, clear.called, reason

    def test_steam_skipped_on_animate(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ml.ALLOW_STEAM_ENV, None)
            rc, played, _, reason = self._run_animate("restore", [client(cls="steam")])
        self.assertEqual(rc, 1)
        self.assertFalse(played)
        self.assertEqual(reason, "excluded_steam_window")

    def test_restore_drops_stale_resized_frame(self):
        meta = {
            "address": "0x5ea3",
            "class": "firefox",
            "pid": 4242,
            "window_rect": {"x": 100.0, "y": 80.0, "w": 800.0, "h": 600.0},
            "capture_rect": {"x": 100.0, "y": 80.0, "w": 800.0, "h": 600.0},
        }
        rc, played, cleared, reason = self._run_animate(
            "restore", [client(cls="firefox", w=1100, h=700)], meta=meta
        )
        self.assertEqual(rc, 1)
        self.assertFalse(played)
        self.assertTrue(cleared)
        self.assertEqual(reason, "window_size_changed")

    def test_restore_rejects_unmapped_window(self):
        rc, played, _, reason = self._run_animate("restore", [client(cls="firefox", mapped=False)])
        self.assertEqual(rc, 1)
        self.assertFalse(played)
        self.assertEqual(reason, "window_unmapped")


class TraceLoggingTests(unittest.TestCase):
    def test_log_window_trace_writes_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "magic-lamp.log")
            with mock.patch.object(ml, "log_file_path", return_value=log_path):
                ml.log_window_trace(
                    "capture",
                    "0x5ea3",
                    "skipped",
                    state=state(cls="steam", pid=4242, xwayland=True),
                    rect=ml.Rect(100, 80, 1100, 700),
                    reason="excluded_steam_window",
                )
            with open(log_path, "r", encoding="utf-8") as fh:
                line = fh.read()
        self.assertIn("[trace] capture", line)
        self.assertIn("addr=0x5ea3", line)
        self.assertIn("class=steam", line)
        self.assertIn("xwayland=1", line)
        self.assertIn("pid=4242", line)
        self.assertIn("outcome=skipped", line)
        self.assertIn("reason=excluded_steam_window", line)


if __name__ == "__main__":
    unittest.main()
