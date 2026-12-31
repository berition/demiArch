#!/usr/bin/env python3
"""Local assistant confirmed settings writes through demiarch mcp (#610, part 2)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import threading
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
        self.assertEqual(message, "Corner rounding set to 8")
        self.assertEqual(self.value("decoration:rounding"), 8)
        self.assertIsNotNone(undo)
        self.assertTrue(undo.undo)
        self.tools.confirm(undo)
        self.assertEqual(self.value("decoration:rounding"), before)

    def test_confirmed_change_is_logged_and_writes_stay_hidden(self):
        key = "decoration:rounding"
        before = self.value(key)
        self.assertIn("--allow-writes", self.tools.mcp.command())
        names = {item["function"]["name"] for item in self.tools.mcp.schemas()}
        self.assertEqual(names, {"list_categories", "list_settings", "search_settings", "get_setting"})
        with self.assertRaises(mcp_mod.Unavailable):
            self.tools.mcp.call("undo", {})
        proposal = self.propose(key, 8)
        self.assertEqual(self.value(key), before)
        _, undo = self.tools.confirm(proposal)
        self.assertEqual(self.value(key), 8)
        self.tools.confirm(undo)
        self.assertEqual(self.value(key), before)
        with open(self.home / ".local" / "state" / "demiarch" / "settings-mcp.log",
                  encoding="utf-8") as fh:
            applied = [r for r in map(json.loads, fh) if r.get("result") == "applied"]
        self.assertEqual([(r["old_value"], r["new_value"]) for r in applied],
                         [(before, 8), (8, before)])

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


    def test_undo_after_unverified_write(self):
        key = "decoration:rounding"
        for failure in ("error", "exception", "mismatch"):
            with self.subTest(failure=failure):
                self.tools.mcp.apply_setting(key, 1)
                proposal = self.propose(key, 8)
                original = self.tools.mcp.read_setting
                count = [0]

                def read(k):
                    count[0] += 1
                    if count[0] == 2:
                        if failure == "exception":
                            raise RuntimeError("read failed")
                        if failure == "error":
                            return {"error": "read failed"}
                        return {"key": k, "value": 9}
                    return original(k)

                with mock.patch.object(self.tools.mcp, "read_setting", side_effect=read):
                    message, undo = self.tools.confirm(proposal)
                self.assertTrue(message.startswith("Error:"))
                self.assertIsNotNone(undo)
                self.assertEqual(self.value(key), 8)
                self.tools.confirm(undo)
                self.assertEqual(self.value(key), 1)

                proposal = self.propose(key, 8)
                count[0] = 0
                with mock.patch.object(self.tools.mcp, "read_setting", side_effect=read):
                    _, undo = self.tools.confirm(proposal)
                self.tools.mcp.apply_setting(key, 3)
                with self.assertRaisesRegex(tools_mod.Rejected, "changed elsewhere"):
                    self.tools.confirm(undo)
                self.assertEqual(self.value(key), 3)

    def test_confirm_compares_booleans_strictly(self):
        key = "decoration:rounding"
        for current, expected in ((1, True), (True, 1), (0, False), (False, 0)):
            with self.subTest(current=current, expected=expected):
                proposal = self.propose(key, 8 if self.value(key) != 8 else 7)
                proposal.old = expected
                with mock.patch.object(self.tools.mcp, "read_setting",
                                       return_value={"key": key, "value": current}), \
                     mock.patch.object(self.tools.mcp, "apply_setting") as apply:
                    with self.assertRaisesRegex(tools_mod.Rejected, "changed elsewhere"):
                        self.tools.confirm(proposal)
                    apply.assert_not_called()
        self.assertTrue(tools_mod.same_value(True, True))
        self.assertTrue(tools_mod.same_value(False, False))
        self.assertFalse(tools_mod.same_value(True, False))

    def test_server_refuses_change_between_client_check_and_write(self):
        key = "decoration:rounding"
        self.tools.mcp.apply_setting(key, 1)
        proposal = self.propose(key, 8)
        original = self.tools.mcp.apply_setting

        def racing(k, value, expect=None):
            original(k, 3)
            return original(k, value, expect=expect)

        with mock.patch.object(self.tools.mcp, "apply_setting", side_effect=racing):
            with self.assertRaisesRegex(tools_mod.Rejected, "changed elsewhere"):
                self.tools.confirm(proposal)
        self.assertEqual(self.value(key), 3)

        _, undo = self.tools.confirm(self.propose(key, 8))
        with mock.patch.object(self.tools.mcp, "apply_setting", side_effect=racing):
            with self.assertRaisesRegex(tools_mod.Rejected, "changed elsewhere"):
                self.tools.confirm(undo)
        self.assertEqual(self.value(key), 3)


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
        undos = [entry for entry in chat.cards if entry[1].undo_action is not None and entry[1].undo_action.state == "pending"]
        self.assertEqual(len(undos), 1)
        chat.new_chat()
        undos = [entry for entry in chat.cards if entry[1].undo_action is not None and entry[1].undo_action.state == "pending"]
        self.assertEqual(len(undos), 1)
        token = undos[0][1].undo_action.token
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


    def open_chat(self):
        chat = assistant.ChatWindow(self.dg, assistant.Connection(1, 1, mock.Mock(return_value=False)))
        chat.win.show_all()
        chat.connect()
        self.pump(lambda: chat.op is None)
        self.addCleanup(chat.close)
        return chat

    def run_main(self, chat, action, condition):
        # Track the watchdog ourselves so a timeout and a success both clean up.
        state = {"done": False, "error": None, "painted": [], "started": False}
        clock = chat.win.get_frame_clock()
        self.assertIsNotNone(clock)

        def painted(*_):
            if not state["started"] or state["done"]:
                return
            try:
                if chat.op is None and condition():
                    state["painted"].append(threading.current_thread() is threading.main_thread())
                    state["done"] = True
                    chat.Gtk.main_quit()
            except Exception as exc:
                state["error"] = exc
                chat.Gtk.main_quit()

        def start():
            state["started"] = True
            try:
                action()
            except Exception as exc:
                state["error"] = exc
                chat.Gtk.main_quit()
            return False

        timed = {"value": False}
        def stop():
            timed["value"] = True
            chat.Gtk.main_quit()
            return False

        handler = clock.connect("after-paint", painted)
        chat.GLib.timeout_add(30, start)
        watchdog = chat.GLib.timeout_add(8000, stop)
        try:
            chat.Gtk.main()
        finally:
            clock.disconnect(handler)
            if not timed["value"]:
                chat.GLib.source_remove(watchdog)
        if state["error"] is not None:
            raise state["error"]
        self.assertTrue(state["done"], "The GTK main loop did not redraw the chat window")
        self.assertEqual(state["painted"], [True])

    def visible_buttons(self, card):
        labels = []
        def walk(widget):
            if not widget.get_visible():
                return
            if isinstance(widget, self.Gtk.Button):
                labels.append((widget.get_label(), widget.get_sensitive()))
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(card)
        return labels

    def add(self, chat, key, value):
        kind, proposal, _ = chat.tools.handle(call("propose_setting", key=key, value=value))
        self.assertEqual(kind, "proposal")
        chat.add_proposal(chat.messages, proposal)
        return chat.card_for(proposal)

    def test_confirm_readback_and_undo_update_same_card_without_input(self):
        chat = self.open_chat()
        mcp = chat.tools.mcp
        mcp.apply_setting("general:border_size", 3)
        entry = self.add(chat, "general:border_size", 0)
        card = entry[0]
        events = []
        apply, read = mcp.apply_setting, mcp.read_setting

        def tracked_apply(key, value, expect=None):
            events.append(("apply", key, value, threading.current_thread() is threading.main_thread()))
            return apply(key, value, expect=expect)

        def tracked_read(key):
            result = read(key)
            events.append(("read", key, result.get("value"), threading.current_thread() is threading.main_thread()))
            return result

        with mock.patch.object(mcp, "apply_setting", side_effect=tracked_apply), \
             mock.patch.object(mcp, "read_setting", side_effect=tracked_read):
            self.run_main(chat, lambda: entry[2][0].clicked(),
                          lambda: entry[3].get_text() == "Borders removed")
            self.assertEqual([e[:3] for e in events], [
                ("read", "windows/border-size", 3),
                ("apply", "windows/border-size", 0),
                ("read", "windows/border-size", 0),
            ])
            self.assertTrue(all(not e[3] for e in events))
            self.assertEqual(len(chat.cards), 1)
            self.assertEqual(self.visible_buttons(card), [("Undo", True)])
            self.assertFalse(entry[1].ui_description.get_visible())

            events.clear()
            self.run_main(chat, lambda: entry[2][0].clicked(),
                          lambda: entry[3].get_text() == "Restored")
            self.assertEqual([e[:3] for e in events], [
                ("read", "windows/border-size", 0),
                ("apply", "windows/border-size", 3),
                ("read", "windows/border-size", 3),
            ])
        self.assertEqual(len(chat.cards), 1)
        self.assertEqual(self.visible_buttons(card), [])

        cancelled = self.add(chat, "general:border_size", 2)
        self.run_main(chat, lambda: cancelled[2][1].clicked(),
                      lambda: cancelled[3].get_text() == "Cancelled. Nothing was done.")
        self.assertEqual(self.visible_buttons(cancelled[0]), [])
        self.assertEqual(mcp.read_setting("general:border_size")["value"], 3)

    def test_readback_errors_keep_guarded_undo(self):
        chat = self.open_chat()
        mcp = chat.tools.mcp
        for failure in ("apply", "mismatch", "readback"):
            with self.subTest(failure=failure):
                entry = self.add(chat, "general:border_size", 4 if failure != "mismatch" else 5)
                original_read = mcp.read_setting
                applied = {"value": False}
                original_apply = mcp.apply_setting

                def apply(key, value, expect=None):
                    if failure == "apply":
                        return {"error": "write failed"}
                    result = original_apply(key, value, expect=expect)
                    applied["value"] = True
                    return result

                def read(key):
                    if applied["value"]:
                        if failure == "readback":
                            raise RuntimeError("read failed")
                        return {"key": key, "value": 9}
                    return original_read(key)

                with mock.patch.object(mcp, "apply_setting", side_effect=apply), \
                     mock.patch.object(mcp, "read_setting", side_effect=read):
                    self.run_main(chat, lambda: entry[2][0].clicked(),
                                  lambda: entry[3].get_text().startswith("Error:"))
                if failure == "apply":
                    self.assertEqual(self.visible_buttons(entry[0]), [])
                    self.assertIsNone(entry[1].undo_action)
                else:
                    self.assertEqual(self.visible_buttons(entry[0]), [("Undo", True)])
                    self.assertIsNotNone(entry[1].undo_action)
                message = entry[3].get_text()
                expected = {
                    "apply": "Could not apply the change: write failed",
                    "mismatch": "Could not verify the change",
                    "readback": "could not be verified",
                }[failure]
                self.assertIn(expected, message)

    def say(self, chat, text):
        chat.entry.set_text(text)
        chat.send()

    def texts(self, widget):
        out = []
        if hasattr(widget, "get_text") and isinstance(widget, self.Gtk.Label):
            out.append(widget.get_text())
        if isinstance(widget, self.Gtk.Container):
            for child in widget.get_children():
                out.extend(self.texts(child))
        return out

    def test_chat_undo_restores_most_recent_card_in_place(self):
        chat = self.open_chat()
        mcp = chat.tools.mcp
        self.say(chat, "can you put it back?")
        self.assertIn("Assistant: There's nothing to undo in this session.", self.texts(chat.messages))
        self.assertEqual(chat.cards, [])

        first = self.add(chat, "decoration:rounding", 7)
        self.run_main(chat, lambda: first[2][0].clicked(),
                      lambda: self.visible_buttons(first[0]) == [("Undo", True)])
        mcp.apply_setting("general:border_size", 3)
        second = self.add(chat, "general:border_size", 0)
        self.run_main(chat, lambda: second[2][0].clicked(),
                      lambda: self.visible_buttons(second[0]) == [("Undo", True)])
        cards = [entry[0] for entry in chat.cards]

        chat.new_chat()
        self.assertEqual([entry[0] for entry in chat.cards], cards)

        self.run_main(chat, lambda: self.say(chat, "can you put it back?"),
                      lambda: second[3].get_text() == "Restored")
        self.assertEqual([entry[0] for entry in chat.cards], cards)
        self.assertEqual(self.visible_buttons(second[0]), [])
        self.assertEqual(self.visible_buttons(first[0]), [("Undo", True)])
        self.assertEqual(mcp.read_setting("general:border_size")["value"], 3)

        # A model tool call without an explicit user undo request changes nothing.
        streams = [[{"message": {"tool_calls": [call("undo_last_change")]}, "done": True}]]
        chat.model = "test-model"
        chat.port = 1
        chat.cache = (assistant.current_mode(), [])
        with mock.patch.object(assistant, "stream", side_effect=lambda *a, **k: iter(streams.pop(0))):
            self.run_main(chat, lambda: self.say(chat, "Please reverse what we just did"),
                          lambda: chat.op is None and any(
                              "use the Undo button" in text for text in self.texts(chat.messages)))
        self.assertEqual(mcp.read_setting("decoration:rounding")["value"], 7)
        self.assertEqual(self.visible_buttons(first[0]), [("Undo", True)])
        self.assertEqual([entry[0] for entry in chat.cards], cards)

        # Exercise the model completion path with a matching user message as well.
        streams = [[{"message": {"tool_calls": [call("undo_last_change")]}, "done": True}]]
        original_pattern = assistant.UNDO_REQUEST

        class DeferFirstCheck:
            calls = 0

            def fullmatch(self, text):
                self.calls += 1
                if self.calls == 1:
                    return None
                return original_pattern.fullmatch(text)

        with mock.patch.object(assistant, "UNDO_REQUEST", DeferFirstCheck()), \
             mock.patch.object(assistant, "stream", side_effect=lambda *a, **k: iter(streams.pop(0))):
            self.run_main(chat, lambda: self.say(chat, "undo"),
                          lambda: first[3].get_text() == "Restored")
        self.assertNotIn("Assistant: Review the proposed action below. Nothing has been changed.",
                         self.texts(chat.messages))
        self.assertTrue(any(text.startswith("Assistant: Restoring the last setting change.")
                            for text in self.texts(chat.messages)))
        self.assertEqual([entry[0] for entry in chat.cards], cards)
        self.assertEqual(self.visible_buttons(first[0]), [])
        self.assertEqual(mcp.read_setting("decoration:rounding")["value"], 0)

    def test_chat_undo_keeps_change_made_elsewhere(self):
        chat = self.open_chat()
        mcp = chat.tools.mcp
        entry = self.add(chat, "decoration:rounding", 7)
        self.run_main(chat, lambda: entry[2][0].clicked(),
                      lambda: self.visible_buttons(entry[0]) == [("Undo", True)])
        mcp.apply_setting("decoration:rounding", 4)
        self.run_main(chat, lambda: self.say(chat, "put it back"),
                      lambda: entry[3].get_text().startswith("Error:"))
        self.assertIn("changed elsewhere", entry[3].get_text())
        self.assertIn("not restored", entry[3].get_text())
        self.assertEqual(self.visible_buttons(entry[0]), [])
        self.assertEqual(mcp.read_setting("decoration:rounding")["value"], 4)
        self.assertEqual(len(chat.cards), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
