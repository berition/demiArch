#!/usr/bin/env python3
"""Local assistant confirmed settings writes through demiarch mcp (#610, part 2)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops" / "shared" / "hypr"

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and shutil.which("xvfb-run") \
        and not os.environ.get("DEMIARCH_TEST_610_WRITE_XVFB"):
    os.environ["DEMIARCH_TEST_610_WRITE_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

try:
    import mcp as installed_mcp
except ImportError:
    MCP_ROOT = None
else:
    MCP_ROOT = str(Path(installed_mcp.__file__).resolve().parent.parent)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HYPR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assistant = load("demiarch_assistant_write", "assistant.py")
tools_mod = load("demiarch_assistant_tools_write", "assistant_tools.py")
mcp_mod = load("demiarch_assistant_mcp_write", "assistant_mcp.py")


def call(name, **args):
    return {"function": {"name": name, "arguments": args}}


class WriteTests(unittest.TestCase):
    def setUp(self):
        if MCP_ROOT is None:
            self.skipTest("python-mcp not found")
        self.home = Path(tempfile.mkdtemp(prefix="demiarch-assistant-write-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_RUNTIME_DIR": str(self.home / "run"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": MCP_ROOT + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
        }
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        (self.home / "run").mkdir(mode=0o700)
        flag = assistant.flag_path()
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("qwen3.5:4b\n")
        self.tools = tools_mod.Tools(CORE, lambda query: [], assistant.Cancelled)
        self.tools.mcp = mcp_mod.Client(CORE)
        self.addCleanup(self.tools.close)

    def value(self, key):
        return self.tools.mcp.read_setting(key).get("value")

    def propose(self, key, value):
        kind, proposal, _ = self.tools.handle(call("propose_setting", key=key, value=value))
        self.assertEqual(kind, "proposal")
        return proposal

    def test_preview_and_cancel_write_nothing(self):
        before = self.value("decoration:rounding")
        proposal = self.propose("decoration:rounding", 8)
        self.assertIn("Current value:", proposal.description)
        self.assertIn("New value:", proposal.description)
        self.assertEqual(self.value("decoration:rounding"), before)
        self.assertTrue(self.tools.cancel(proposal))
        self.assertEqual(self.value("decoration:rounding"), before)

    def test_apply_and_undo(self):
        before = self.value("decoration:rounding")
        proposal = self.propose("decoration:rounding", 8)
        message, undo = self.tools.confirm(proposal)
        self.assertIn("Changed", message)
        self.assertEqual(self.value("decoration:rounding"), 8)
        self.assertIsNotNone(undo)
        self.assertTrue(undo.undo)
        self.tools.confirm(undo)
        self.assertEqual(self.value("decoration:rounding"), before)

    def test_stale_value_is_refused(self):
        proposal = self.propose("decoration:rounding", 8)
        self.tools.mcp.apply_setting("decoration:rounding", 4)
        with self.assertRaises(tools_mod.Rejected):
            self.tools.confirm(proposal)
        self.assertEqual(self.value("decoration:rounding"), 4)

    def test_undo_refuses_if_value_changed(self):
        proposal = self.propose("decoration:rounding", 8)
        _, undo = self.tools.confirm(proposal)
        self.tools.mcp.apply_setting("decoration:rounding", 3)
        with self.assertRaises(tools_mod.Rejected):
            self.tools.confirm(undo)
        self.assertEqual(self.value("decoration:rounding"), 3)

    def test_protected_advanced_and_control_characters(self):
        before = self.value("decoration:rounding")
        for key, value in (
            ("displays/resolution", "1"),
            ("bar/rounding_power", 4),
            ("decoration:rounding", "8\n9"),
            ("decoration:rounding", "8\t9"),
            ("decoration:rounding", ["8\r"]),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(tools_mod.Rejected):
                    self.tools.handle(call("propose_setting", key=key, value=value))
        self.assertEqual(self.value("decoration:rounding"), before)

    def test_exceptions_still_propose(self):
        for name, args in (
            ("set_volume", {"percent": 40}),
            ("set_mode", {"mode": "tiling"}),
            ("set_reduced_effects", {"state": "on"}),
        ):
            with self.subTest(name=name):
                kind, proposal, _ = self.tools.handle(call(name, **args))
                self.assertEqual(kind, "proposal")
                self.assertEqual(proposal.state, "pending")
                self.tools.cancel(proposal)

    def test_old_tools_and_shell_are_rejected(self):
        for name in ("set_hyprland_setting", "read_hyprland_setting", "shell", "set_setting"):
            with self.subTest(name=name):
                with self.assertRaises(tools_mod.Rejected):
                    self.tools.handle(call(name, key="decoration:rounding", value=8))
        source = (HYPR / "assistant_tools.py").read_text() + (HYPR / "assistant_mcp.py").read_text()
        self.assertNotIn("import settings_adapters", source)
        self.assertNotIn("from settings_adapters", source)
        self.assertNotIn("hyprland-settings.sh", source)
        self.assertNotIn("shell=True", source)


class WindowUndoTests(unittest.TestCase):
    def setUp(self):
        if MCP_ROOT is None:
            self.skipTest("python-mcp not found")
        try:
            sys.path.insert(0, str(HYPR))
            import demiarch_gtk as dg
            from gi.repository import GLib, Gtk
        except (ImportError, ValueError):
            self.skipTest("GTK3 is not available")
        if not Gtk.init_check()[0]:
            self.skipTest("No display")
        self.dg, self.GLib, self.Gtk = dg, GLib, Gtk
        self.home = Path(tempfile.mkdtemp(prefix="demiarch-assistant-undo-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        patch = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_RUNTIME_DIR": str(self.home / "run"),
            "PYTHONPATH": MCP_ROOT,
        })
        patch.start()
        self.addCleanup(patch.stop)
        (self.home / "run").mkdir(mode=0o700)
        flag = assistant.flag_path()
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("qwen3.5:4b\n")

    def pump(self, condition, timeout=8):
        context = self.GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if condition():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for the chat window")

    def test_undo_survives_new_chat_and_clears_on_close(self):
        chat = assistant.ChatWindow(self.dg, assistant.Connection(1, 1, mock.Mock(return_value=False)))
        chat.win.show_all()
        chat.connect()
        self.pump(lambda: chat.op is None)
        kind, proposal, _ = chat.tools.handle(call("propose_setting", key="decoration:rounding", value=7))
        self.assertEqual(kind, "proposal")
        chat.add_proposal(chat.messages, proposal)
        chat.confirm_proposal(proposal)
        self.pump(lambda: chat.op is None)
        undos = [entry for entry in chat.cards if entry[1].undo and entry[1].state == "pending"]
        self.assertEqual(len(undos), 1)
        chat.new_chat()
        undos = [entry for entry in chat.cards if entry[1].undo and entry[1].state == "pending"]
        self.assertEqual(len(undos), 1)
        token = undos[0][1].token
        chat.close()
        self.assertNotIn(token, chat.tools.proposals)
        self.assertTrue(chat.tools.closed)

    def card_labels(self, card):
        labels = []

        def walk(widget):
            if isinstance(widget, self.Gtk.Button):
                labels.append(widget.get_label())
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)

        walk(card)
        return labels

    def test_exceptions_use_the_same_confirm_card(self):
        chat = assistant.ChatWindow(self.dg, assistant.Connection(1, 1, mock.Mock(return_value=False)))
        chat.win.show_all()
        chat.connect()
        self.pump(lambda: chat.op is None)
        kind, setting, _ = chat.tools.handle(call("propose_setting", key="decoration:rounding", value=6))
        self.assertEqual(kind, "proposal")
        setting_card = chat.add_proposal(chat.messages, setting)
        for name, args in (
            ("set_volume", {"percent": 40}),
            ("set_mode", {"mode": "tiling"}),
            ("set_reduced_effects", {"state": "on"}),
        ):
            with self.subTest(name=name):
                kind, proposal, _ = chat.tools.handle(call(name, **args))
                self.assertEqual(kind, "proposal")
                card = chat.add_proposal(chat.messages, proposal)
                self.assertEqual(type(card), type(setting_card))
                self.assertEqual(self.card_labels(card), ["Confirm", "Cancel"])
                self.assertEqual(self.card_labels(card), self.card_labels(setting_card))
                chat.cancel_proposal(proposal)
        chat.cancel_proposal(setting)
        chat.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
