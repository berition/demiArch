#!/usr/bin/env python3
"""Local assistant read-only settings MCP client (#610, part 1)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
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


    def fake_client(self, hang=None):
        script = Path(self.home) / "fake-mcp.py"
        script.write_text(
            "import json, os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "hang = sys.argv[1]\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    if 'id' not in req: continue\n"
            "    method = req['method']\n"
            "    if (hang == 'initialize' and method == 'initialize') or "
            "(hang == 'call' and method == 'tools/call'):\n"
            "        with open(sys.argv[2], 'w') as f: f.write(str(os.getpid()))\n"
            "        while True: time.sleep(1)\n"
            "    if method == 'initialize':\n"
            "        result = {}\n"
            "    elif method == 'tools/list':\n"
            "        result = {'tools': [{'name': 'get_setting', 'inputSchema': {'type': 'object'}}]}\n"
            "    else:\n"
            "        args = req['params']['arguments']\n"
            "        advanced = args.get('key') == 'advanced'\n"
            "        data = {'key': args.get('key'), 'value': 'private-advanced-value' if advanced else 2,"
            " 'type': 'str' if advanced else 'int'}\n"
            "        if args.get('detail') and args.get('key') != 'missing-detail':\n"
            "            data['advanced'] = advanced\n"
            "        result = {'content': [{'type': 'text', 'text': json.dumps(data)}]}\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}) + '\\n')\n"
            "    sys.stdout.flush()\n")
        self.marker = Path(self.home) / "waiting"
        self.marker.unlink(missing_ok=True)
        client = self.client()
        client.command = lambda: [sys.executable, str(script), hang or "", str(self.marker)]
        return client

    def test_close_stops_unresponsive_server_without_waiting_for_lock(self):
        for phase in ("initialize", "call"):
            with self.subTest(phase=phase):
                client = self.fake_client(phase)
                if phase == "call":
                    client.start()
                errors = []

                def work():
                    try:
                        if phase == "initialize":
                            client.start()
                        else:
                            client.call("get_setting", {"key": "normal"})
                    except mcp_client.Unavailable as exc:
                        errors.append(exc)

                worker = threading.Thread(target=work, daemon=True)
                worker.start()
                deadline = time.monotonic() + 5
                while not self.marker.exists() or not self.marker.read_text():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.01)
                proc = client.proc
                started = time.monotonic()
                client.close()
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertIsNotNone(proc.poll())
                self.assertFalse(Path(f"/proc/{proc.pid}").exists())
                worker.join(timeout=2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(len(errors), 1)
                self.assertIsNone(client.proc)

    def test_initialize_and_calls_time_out(self):
        with mock.patch.object(mcp_client, "INIT_TIMEOUT", 0.2), \
             mock.patch.object(mcp_client, "CALL_TIMEOUT", 0.2):
            for phase in ("initialize", "call"):
                with self.subTest(phase=phase):
                    client = self.fake_client(phase)
                    if phase == "call":
                        client.start()
                    with mock.patch.object(mcp_client, "INIT_TIMEOUT",
                                           0.2 if phase == "initialize" else 5):
                        started = time.monotonic()
                        with self.assertRaisesRegex(mcp_client.Unavailable, "did not respond in time"):
                            if phase == "initialize":
                                client.start()
                            else:
                                client.call("get_setting", {"key": "normal"})
                        self.assertLess(time.monotonic() - started, 4)
                    self.assertIsNone(client.proc)
                    client.close()

    def test_get_setting_refuses_advanced_settings(self):
        client = self.fake_client()
        normal = json.loads(client.call("get_setting", {"key": "normal"}))
        self.assertEqual(normal, {"key": "normal", "value": 2, "type": "int"})
        for key in ("advanced", "missing-detail"):
            result = client.call("get_setting", {"key": key, "detail": False})
            self.assertIn("error", json.loads(result))
            self.assertNotIn("private-advanced-value", result)
        client.close()
        if self.sdk is not None:
            real = self.client()
            result = json.loads(real.call("get_setting", {"key": "bar/rounding_power"}))
            self.assertIn("Advanced", result.get("error", ""))
            self.assertNotIn("value", result)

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
