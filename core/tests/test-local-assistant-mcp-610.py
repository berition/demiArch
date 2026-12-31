#!/usr/bin/env python3
"""Local assistant read-only settings MCP client (#610, part 1)."""
import importlib.util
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
        and not os.environ.get("DEMIARCH_TEST_610_MCP_XVFB"):
    os.environ["DEMIARCH_TEST_610_MCP_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HYPR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assistant = load("demiarch_assistant", "assistant.py")
mcp_client = load("demiarch_assistant_mcp", "assistant_mcp.py")


class McpClientTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="demiarch-assistant-mcp-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        try:
            import mcp
        except ImportError:
            self.sdk = None
        else:
            self.sdk = os.path.dirname(os.path.dirname(os.path.abspath(mcp.__file__)))
            os.environ["PYTHONPATH"] = self.sdk + (
                os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")

    def client(self):
        client = mcp_client.Client(CORE)
        self.addCleanup(client.close)
        return client

    def test_lazy_start_reads_and_closes(self):
        if self.sdk is None:
            self.skipTest("python-mcp not found")
        client = self.client()
        self.assertIsNone(client.proc)
        names = [item["function"]["name"] for item in client.schemas()]
        self.assertEqual(names, ["list_categories", "list_settings", "search_settings", "get_setting"])
        self.assertIsNotNone(client.proc)
        self.assertNotIn("set_setting", names)
        for schema in client.schemas():
            props = schema["function"]["parameters"].get("properties", {})
            self.assertNotIn("detail", props)
            self.assertNotIn("include_advanced", props)
        got = client.call("get_setting", {"key": "general:gaps_in"})
        self.assertIn("gaps", got)
        found = client.call("search_settings", {"query": "gaps"})
        self.assertIn("settings", found)
        listed = client.call("list_settings", {})
        self.assertIn("settings", listed)
        cats = client.call("list_categories", {})
        self.assertIn("categories", cats)
        proc = client.proc
        client.close()
        self.assertIsNotNone(proc.poll())

    def test_missing_server_is_unavailable(self):
        client = self.client()
        client.command = lambda: ["bash", os.path.join(self.home, "missing-mcp")]
        self.assertEqual(client.schemas(), [])
        self.assertFalse(client.available())
        with self.assertRaises(mcp_client.Unavailable):
            client.call("get_setting", {"key": "general:gaps_in"})

    def test_write_tool_is_not_exposed(self):
        client = self.client()
        with self.assertRaises(mcp_client.Unavailable):
            client.call("set_setting", {"key": "general:gaps_in", "value": 9})


class WindowFallbackTests(unittest.TestCase):
    def setUp(self):
        try:
            sys.path.insert(0, str(HYPR))
            import demiarch_gtk as dg
            from gi.repository import GLib, Gtk
        except (ImportError, ValueError):
            self.skipTest("GTK3 is not available")
        if not Gtk.init_check()[0]:
            self.skipTest("No display")
        self.dg, self.GLib, self.Gtk = dg, GLib, Gtk
        self.home = tempfile.mkdtemp(prefix="demiarch-assistant-window-")
        self.addCleanup(shutil.rmtree, self.home, True)
        patch = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_RUNTIME_DIR": os.path.join(self.home, "run"),
        })
        patch.start()
        self.addCleanup(patch.stop)
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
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

    def open(self):
        absent = assistant.Connection(1, 1, mock.Mock(return_value=False))
        # Ports 1 are not Ollama; the service starter returns False.
        chat = assistant.ChatWindow(self.dg, absent)
        chat.win.show_all()
        self.addCleanup(chat.close)
        chat.connect()
        self.pump(lambda: chat.op is None)
        return chat

    def texts(self, chat):
        out = []
        def walk(widget):
            if isinstance(widget, self.Gtk.Label):
                out.append(widget.get_text())
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(chat.messages)
        return "\n".join(out)

    def test_docs_chat_without_ollama(self):
        chat = self.open()
        self.assertIsNone(chat.model)
        self.assertTrue(chat.entry.get_sensitive())
        chat.entry.set_text("keyboard shortcuts")
        chat.send_button.clicked()
        self.pump(lambda: chat.op is None)
        text = self.texts(chat)
        self.assertIn("No local model is available", text)
        self.assertTrue(chat.win.get_visible())

    def test_settings_tools_unavailable_without_python_mcp(self):
        chat = self.open()
        client = chat.tools.mcp
        client.command = lambda: ["bash", "-c", "echo missing >&2; exit 1"]
        self.assertEqual(client.schemas(), [])
        kind, label, output = chat.tools.handle({
            "function": {"name": "get_setting", "arguments": {"key": "general:gaps_in"}}
        })
        self.assertEqual(kind, "read")
        self.assertIn("unavailable", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
