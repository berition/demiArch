#!/usr/bin/env python3
"""Stuck taskbar hover preview after its window closes or the screensaver starts (demiArch #592).

  python3 core/tests/test-bar-tooltip-stuck-592.py
"""
import importlib.util
import os
import sys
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


def client(address, cls="ghostty"):
    return {"address": address, "class": cls}


class StuckPreview592(unittest.TestCase):
    def test_keeps_preview_while_its_window_is_open(self):
        clients = [client("0x1"), client("0x2", "brave-browser")]
        self.assertFalse(bar.hover_preview_should_hide("0x2", clients))

    def test_hides_preview_when_its_window_closed(self):
        self.assertTrue(bar.hover_preview_should_hide("0x2", [client("0x1")]))
        self.assertTrue(bar.hover_preview_should_hide("0x2", []))

    def test_hides_preview_when_screensaver_opens(self):
        for cls in ("org.demiarch.screensaver", "demiarch-screensaver"):
            clients = [client("0x1"), client("0x9", cls)]
            self.assertTrue(bar.hover_preview_should_hide("0x1", clients), cls)

    def test_screensaver_initial_class_counts(self):
        clients = [client("0x1"), {"address": "0x9", "class": "", "initialClass": "org.demiarch.screensaver"}]
        self.assertTrue(bar.hover_preview_should_hide("0x1", clients))

    def test_no_preview_address_is_left_alone(self):
        self.assertFalse(bar.hover_preview_should_hide(None, []))

    def test_rebuild_dismisses_stale_preview(self):
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("        def _rebuild_workspaces(self):")
        body = src[start:src.index("\n        def ", start + 10)]
        self.assertIn("self._dismiss_stale_hover_preview()", body)
        show = src.index("        def _show_hover_preview(")
        end = src.index("        def _schedule_hide_hover_preview(", show)
        self.assertIn("self._preview_address = ", src[show:end])


if __name__ == "__main__":
    unittest.main(verbosity=2)
