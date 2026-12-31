#!/usr/bin/env python3
"""Local assistant as a shared bottom-center tray panel (#610)."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
import sys
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("assistant_panel_base", str(HERE / "test-local-assistant-610.py"))
spec = importlib.util.spec_from_loader(loader.name, loader)
base = importlib.util.module_from_spec(spec)
loader.exec_module(base)
assistant = base.assistant


class AssistantPanelTests(base.WindowTests):
    def setUp(self):
        super().setUp()
        self.enable()
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def chat_window(self):
        self.c = self.open(self.absent())
        return self.c

    def dismiss(self, kind):
        from gi.repository import Gdk
        win = self.c.win
        win._placement_guard_until = 0
        if kind == "leave":
            event = Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY)
            event.detail = Gdk.NotifyType.NONLINEAR
            win._on_pointer_enter(win, event)
            win._on_pointer_leave(win, event)
            if win._leave_close_source is not None:
                self.wait(0.55)
        elif kind == "outside":
            if win.hold_open:
                win._outside_click()
            else:
                self.assertIsNotNone(win._backdrop)
                win._backdrop.on_click()
        elif kind == "focus":
            with mock.patch.object(win, "has_toplevel_focus", return_value=False):
                win._close_if_still_unfocused()
        self.wait(0.05)

    def wait(self, seconds):
        end = time.monotonic() + seconds
        context = self.GLib.MainContext.default()
        while time.monotonic() < end:
            while context.pending():
                context.iteration(False)
            time.sleep(0.01)

    def card(self):
        p = assistant.toolset.Proposal("set_mode", {"mode": "tiling"}, "Switch to tiling?", [])
        self.c.tools.proposals[p.token] = p
        self.c.add_proposal(self.c.messages, p)
        return p

    def test_shared_bottom_center_panel_and_class(self):
        c = self.chat_window()
        win = c.win
        self.assertIsInstance(win, self.dg.CornerPanelWindow)
        self.assertEqual(win.anchor, "south")
        self.assertEqual(win.window_class, "org.demiarch.panel.south")
        self.assertEqual(self.GLib.get_prgname(), "org.demiarch.panel.south")
        self.assertIsNotNone(win.header)
        self.assertTrue(win.close_on_leave)
        self.assertEqual(win._placer.anchor, "south")
        monitor = {
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        x, y = self.dg.compute_popup_position(win.anchor, 560, 600, monitor)
        self.assertEqual(x, (1920 - 560) // 2)
        self.assertGreater(y, 1080 // 4)
        self.assertLessEqual(y + 600, 1080 - 44)
        rules = (base.HYPR / "rules.lua").read_text()
        block = rules[rules.index('name = "bar-corner-panel"'):]
        block = block[:block.index("})")]
        pattern = re.search(r'class\s*=\s*"([^"]+)"', block).group(1)
        self.assertRegex(win.window_class, pattern)
        self.assertNotIn("no_blur = true", block)

    def test_open_focuses_panel_and_moves_cursor_to_its_center(self):
        c = self.chat_window()
        c.win.hide()
        calls = []
        client = {"address": "0xabc", "pid": os.getpid(), "class": "org.demiarch.panel.south",
                  "at": [680, 430], "size": [560, 600], "mapped": True}
        other = dict(client, address="0xdef", pid=os.getpid() + 100000)

        def dispatch(expr, **kwargs):
            calls.append(expr)
            return True

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg, "hyprctl_json", side_effect=lambda args, **kw:
                               [other, client] if args == ["clients"] else None), \
             mock.patch.object(self.dg, "hyprctl_dispatch", side_effect=dispatch), \
             mock.patch.object(c.win, "present", wraps=c.win.present) as present:
            c.win.show()
            self.pump(lambda: len(calls) >= 2)
            self.assertTrue(present.called)
        self.assertEqual(calls, [
            'hl.dsp.focus({ window = "address:0xabc" })',
            "hl.dsp.cursor.move({ x = 960, y = 730 })",
        ])
        self.assertIs(c.win.get_focus(), c.entry)
        self.assertTrue(c.win._pointer_inside)

    def test_cursor_leave_closes_panel(self):
        self.chat_window()
        self.dismiss("leave")
        self.pump(lambda: self.c.closed)

    def test_outside_click_closes_panel(self):
        self.chat_window()
        self.dismiss("outside")
        self.pump(lambda: self.c.closed)

    def test_pending_confirm_card_keeps_panel_open(self):
        c = self.chat_window()
        p = self.card()
        for kind in ("leave", "outside", "focus"):
            self.dismiss(kind)
            self.assertFalse(c.closed, kind)
        c.cancel_proposal(p)
        self.assertFalse(c.win.hold_open)
        self.assertFalse(c.closed)
        self.dismiss("leave")
        self.pump(lambda: c.closed)

    def test_streaming_reply_keeps_panel_open(self):
        c = self.chat_window()
        c.model = "qwen3.5:4b"
        c.port = 1
        c.cache = (assistant.current_mode(), [])
        started = threading.Event()

        def converse(port, model, messages, op, on_text, tools, on_read=None):
            on_text("Working on it.")
            started.set()
            self.release.wait(5)
            return []

        with mock.patch.object(assistant, "converse", side_effect=converse):
            self.send("Hello")
            self.pump(started.is_set)
            self.pump(lambda: "Working on it." in self.texts())
            for kind in ("leave", "outside", "focus"):
                self.dismiss(kind)
                self.assertFalse(c.closed, kind)
            self.release.set()
            self.pump(lambda: c.op is None)
        self.assertFalse(c.win.hold_open)
        self.assertFalse(c.closed)
        self.dismiss("outside")
        self.pump(lambda: c.closed)

    def test_close_clears_chat(self):
        c = self.chat_window()
        self.send("keyboard shortcuts")
        self.pump(lambda: c.op is None)
        p = self.card()
        c.entry.set_text("unsent question")
        self.assertTrue(c.history)
        self.assertTrue(c.messages.get_children())
        c.win.close()
        self.pump(lambda: c.closed)
        self.assertEqual(c.history, [])
        self.assertEqual(c.cards, [])
        self.assertEqual(c.messages.get_children(), [])
        self.assertEqual(c.entry.get_text(), "")
        self.assertNotIn(p.token, c.tools.proposals)


    def test_direct_close_hides_panel_and_backdrop(self):
        c = self.chat_window()
        backdrop = c.win._backdrop
        self.assertIsNotNone(backdrop)
        c.close()
        self.assertFalse(c.win.get_visible())
        self.assertFalse(any(window.get_visible() for window in backdrop.windows))


for _name in dir(base.WindowTests):
    if _name.startswith("test_") and _name not in AssistantPanelTests.__dict__:
        setattr(AssistantPanelTests, _name, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
