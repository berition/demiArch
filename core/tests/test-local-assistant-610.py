#!/usr/bin/env python3
"""Local AI assistant (#610): endpoints, retrieval, keybind, single instance and chat window."""
import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops" / "shared" / "hypr"

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and shutil.which("xvfb-run") \
        and not os.environ.get("DEMIARCH_TEST_610_XVFB"):
    os.environ["DEMIARCH_TEST_610_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

spec = importlib.util.spec_from_file_location("demiarch_assistant", HYPR / "assistant.py")
assistant = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assistant)


class FakeOllama:
    def __init__(self, models=(), active=True):
        self.models = list(models)
        self.requests = []
        self.active = active
        self.pull_mode = "ok"
        self.hold_chat = False
        self.hold_pull = False
        self.release = threading.Event()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def emit(self, item):
                self.wfile.write(json.dumps(item).encode() + b"\n")
                self.wfile.flush()

            def handle_request(self):
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(length)) if length else None
                    fake.requests.append((self.command, self.path, body))
                    if not fake.active:
                        self.send_error(503)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    if self.path == "/api/tags":
                        self.emit({"models": [m if isinstance(m, dict) else {"name": m, "model": m}
                                              for m in fake.models]})
                    elif self.path == "/api/chat":
                        self.emit({"message": {"role": "assistant", "content": "Hello "}, "done": False})
                        if fake.hold_chat:
                            fake.release.wait(5)
                        self.emit({"message": {"role": "assistant", "content": "from demiArch."}, "done": True})
                    elif self.path == "/api/pull":
                        self.emit({"status": "downloading", "digest": "a", "total": 100, "completed": 40})
                        if fake.hold_pull:
                            fake.release.wait(5)
                            return
                        if fake.pull_mode == "error":
                            self.emit({"error": "download interrupted"})
                            return
                        fake.models.append(body["model"])
                        self.emit({"status": "success"})
                    else:
                        self.emit({"error": "unknown path"})
                except (BrokenPipeError, ConnectionResetError):
                    pass

            do_GET = handle_request
            do_POST = handle_request

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02},
                                       daemon=True)
        self.thread.start()

    def paths(self):
        return [path for _, path, _ in self.requests]

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="da610-")
        self.home = Path(self.tmp.name)
        self.runtime = self.home / "run"
        self.runtime.mkdir(mode=0o700)
        bindir = self.home / "bin"
        bindir.mkdir()
        fake_ctl = bindir / "systemctl"
        fake_ctl.write_text("#!/bin/sh\nexit 1\n")
        fake_ctl.chmod(0o755)
        env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            "HTTP_PROXY": "http://192.0.2.1:9",
            "http_proxy": "http://192.0.2.1:9",
            "NO_PROXY": "",
            "no_proxy": "",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.allowed = set()
        self.violations = []
        original_connect = socket.socket.connect
        original_connect_ex = socket.socket.connect_ex
        original_dns = socket.getaddrinfo

        def check(sock, address):
            if sock.family == socket.AF_UNIX:
                return
            if not (isinstance(address, tuple) and address[0] == "127.0.0.1" and address[1] in self.allowed):
                self.violations.append(address)
                raise AssertionError(f"Unexpected network connection: {address}")

        def connect(sock, address):
            check(sock, address)
            return original_connect(sock, address)

        def connect_ex(sock, address):
            check(sock, address)
            return original_connect_ex(sock, address)

        def dns(host, *args, **kwargs):
            if host != "127.0.0.1":
                self.violations.append(host)
                raise AssertionError(f"Unexpected DNS lookup: {host}")
            return original_dns(host, *args, **kwargs)

        for p in (mock.patch.object(socket.socket, "connect", connect),
                  mock.patch.object(socket.socket, "connect_ex", connect_ex),
                  mock.patch.object(socket, "getaddrinfo", dns),
                  mock.patch.object(assistant.shutil, "which", wraps=self._which(shutil.which))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: self.assertEqual(self.violations, []))

    @staticmethod
    def _which(original):
        def which(name, *args, **kwargs):
            return None if name == "nvidia-smi" else original(name, *args, **kwargs)
        return which

    def fake(self, models=(), active=True):
        server = FakeOllama(models, active)
        self.allowed.add(server.port)
        self.addCleanup(server.close)
        return server

    def absent(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.allowed.add(port)
        return port

    def enable(self, model="qwen3.5:4b"):
        path = assistant.flag_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(model + "\n")

    def connection(self, system, own, service):
        return assistant.Connection(system, own, service)


class EndpointTests(Base):
    def test_reuses_running_system_service_and_its_model(self):
        system = self.fake(["qwen3.5:9b"])
        own = self.fake(["qwen3.5:4b"])
        service = mock.Mock(return_value=True)
        c = self.connection(system.port, own.port, service)
        port, installed = c.select()
        self.assertEqual(port, system.port)
        self.assertEqual(assistant.choose_model(installed, "qwen3.5:4b"), "qwen3.5:9b")
        c.close()
        service.assert_not_called()
        self.assertEqual(system.paths(), ["/api/tags"])
        self.assertEqual(own.requests, [])

    def test_starts_own_service_when_system_is_absent(self):
        own = self.fake(["qwen3.5:4b"], active=False)
        calls = []

        def service(action):
            calls.append(action)
            own.active = action == "start"
            return True

        c = self.connection(self.absent(), own.port, service)
        self.assertEqual(c.select(wait=1), (own.port, ["qwen3.5:4b"]))
        c.close()
        self.assertEqual(calls, ["start", "stop"])

    def test_uses_already_running_own_service_without_stopping_it(self):
        system = self.fake(active=False)
        own = self.fake()
        service = mock.Mock(return_value=True)
        c = self.connection(system.port, own.port, service)
        self.assertEqual(c.select(), (own.port, []))
        c.close()
        service.assert_not_called()

    def test_nothing_available(self):
        service = mock.Mock(return_value=False)
        self.assertIsNone(self.connection(self.absent(), self.absent(), service).select(wait=0))
        service.assert_called_once_with("start")

    def test_started_service_that_never_answers_is_stopped(self):
        service = mock.Mock(return_value=True)
        self.assertIsNone(self.connection(self.absent(), self.absent(), service).select(wait=0))
        self.assertEqual([c.args[0] for c in service.call_args_list], ["start", "stop"])

    def test_ignores_cloud_and_unsupported_models(self):
        system = self.fake([
            {"name": "qwen3.5:9b", "remote_host": "https://ollama.com"},
            "some-other:latest",
        ])
        self.assertEqual(assistant.probe(system.port), [])
        self.assertIsNone(assistant.choose_model([]))

    def test_defaults_are_distinct_loopback_ports(self):
        self.assertEqual(assistant.SYSTEM_PORT, 11434)
        self.assertNotEqual(assistant.OWN_PORT, assistant.SYSTEM_PORT)


class RetrievalTests(Base):
    def set_mode(self, mode):
        path = self.home / ".local" / "state" / "demiarch" / "desktop-mode"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(mode + "\n")

    def test_retrieval_in_both_modes(self):
        for mode, other in (("floating", "tiling"), ("tiling", "floating")):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(assistant.current_mode(), mode)
                chunks = assistant.load_chunks()
                sources = {c["source"] for c in chunks}
                self.assertIn(f"{mode} keyboard cheatsheet", sources)
                self.assertNotIn(f"{other} keyboard cheatsheet", sources)
                self.assertTrue({"README.md", "docs/displays.md", "settings.sh list",
                                 "hyprland-settings-schema.json"} <= sources)
                keys = assistant.search(chunks, "Super Shift Space local AI assistant")
                self.assertTrue(any(c["source"] == f"{mode} keyboard cheatsheet"
                                    and "Super + Shift + Space" in c["text"] for c in keys))
                setting = assistant.search(chunks, "border size")
                self.assertTrue(any("general:border_size" in c["text"] for c in setting))
                panel = assistant.search(chunks, "refresh rate monitor")
                self.assertTrue(any(c["source"] == "settings.sh list" and c["title"] == "Displays"
                                    for c in panel))
                messages = assistant.build_messages([], "border size", setting, mode)
                self.assertIn(f"current desktop mode is {mode}", messages[0]["content"])
                self.assertIn("general:border_size", messages[0]["content"])

    def test_initial_mode_and_installed_docs_layout(self):
        cfg = self.home / ".config" / "hypr"
        cfg.mkdir(parents=True)
        (cfg / "mode.lua").symlink_to(CORE / "desktops" / "tiling" / "mode.lua")
        self.assertEqual(assistant.current_mode(), "tiling")
        installed = self.home / "toolbox"
        installed.mkdir()
        self.assertIsNone(assistant.docs_root(installed))
        (installed / "docs").mkdir()
        (installed / "docs" / "sample.md").write_text("# Sample\nOffline zebra documentation.\n")
        chunks = assistant.load_chunks(installed, "tiling")
        self.assertEqual(assistant.search(chunks, "zebra")[0]["source"], "docs/sample.md")
        self.assertEqual(assistant.search(chunks, "the and"), [])

    def test_keybind_is_always_present(self):
        lua = shutil.which("lua") or shutil.which("lua5.4")
        self.assertIsNotNone(lua, "lua is required")
        script = r'''
local bound = {}
local function node()
 return setmetatable({}, {
   __index=function(_, k) if k == "exec_cmd" then return function(c) return c end end return node() end,
   __call=function() return "" end})
end
hl = {dsp=node(), config=function() end}
function hl.bind(key, action, opts) bound[#bound+1] = {key, action} end
dofile(arg[1])
for _, b in ipairs(bound) do
 if b[1] == "SUPER + SHIFT + SPACE" then print(b[1] .. "\t" .. tostring(b[2])) end
end
'''
        def run():
            result = subprocess.run([lua, "-", str(HYPR / "binds.lua")], input=script,
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            return [line for line in result.stdout.splitlines() if line]

        initial = run()
        self.assertEqual(len(initial), 1)
        self.enable()
        bound = run()
        self.assertEqual(len(bound), 1)
        cfg = self.home / ".config" / "hypr"
        cfg.mkdir(parents=True)
        (cfg / "binds.lua").symlink_to(HYPR / "binds.lua")
        # Resolve the command without opening a window.
        command = bound[0].split("\t", 1)[1]
        dry = subprocess.run(["/bin/sh", "-c", command.replace("bash ", "printf '%s\\n' ", 1)],
                             capture_output=True, text=True, timeout=5)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(dry.stdout.strip(), str(HYPR / "assistant-launch.sh"))
        self.assertEqual(initial, bound)
        assistant.flag_path().unlink()
        self.assertEqual(run(), bound)

    def test_both_cheatsheets(self):
        for mode in ("floating", "tiling"):
            text = (CORE / "desktops" / mode / "cheatsheet.txt").read_text()
            self.assertEqual(text.count("Super + Shift + Space"), 1, mode)
            self.assertIn("open the local AI assistant, or show how to turn it on", text)
        self.assertIn("test-local-assistant-610", (CORE / "tests" / "run-all.sh").read_text().split())


class InstanceTests(Base):
    def test_single_instance_notifies_and_releases(self):
        first = assistant.SingleInstance()
        second = assistant.SingleInstance()
        try:
            self.assertTrue(first.acquire())
            child = subprocess.run(
                [sys.executable, "-B", "-c",
                 "import importlib.util,sys;"
                 "s=importlib.util.spec_from_file_location('a',sys.argv[1]);"
                 "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                 "i=m.SingleInstance();r=i.acquire();i.close();print(r)",
                 str(HYPR / "assistant.py")],
                capture_output=True, text=True, timeout=5)
            self.assertEqual(child.returncode, 0, child.stderr)
            self.assertEqual(child.stdout.strip(), "False")
            self.assertTrue(first.accept())
            self.assertTrue(os.path.exists(first.sock_path))
        finally:
            second.close()
            first.close()
        self.assertFalse(os.path.exists(first.sock_path))
        again = assistant.SingleInstance()
        try:
            # A stale socket left by a crash is replaced by the lock owner.
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
                stale.bind(again.sock_path)
            self.assertTrue(again.acquire())
        finally:
            again.close()


class WindowTests(Base):
    def setUp(self):
        super().setUp()
        try:
            sys.path.insert(0, str(HYPR))
            import demiarch_gtk as dg
            from gi.repository import GLib, Gtk
        except (ImportError, ValueError):
            self.skipTest("GTK3 is not available")
        if not Gtk.init_check()[0]:
            self.skipTest("No display")
        self.dg, self.GLib, self.Gtk = dg, GLib, Gtk
        self.gtk_errors = []
        hook = mock.patch.object(sys, "excepthook",
                                 lambda *e: self.gtk_errors.append("".join(traceback.format_exception(*e))))
        hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(lambda: self.assertEqual(self.gtk_errors, []))

    def pump(self, condition, timeout=5):
        context = self.GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if condition():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for the chat window")

    def open(self, system_port):
        self.chat = assistant.ChatWindow(
            self.dg, assistant.Connection(system_port, self.absent(), mock.Mock(return_value=False)))
        self.chat.win.show_all()

        def destroy():
            self.chat.close()
            if not getattr(self, "_destroyed", False):
                self.chat.win.destroy()
        self.addCleanup(destroy)
        # SettingsWindow connects destroy to Gtk.main_quit; harmless without a main loop.
        self.chat.connect()
        self.pump(lambda: self.chat.op is None)
        return self.chat

    def texts(self):
        out = []

        def walk(widget):
            if isinstance(widget, self.Gtk.Label):
                out.append(widget.get_text())
            elif isinstance(widget, self.Gtk.Button):
                out.append(widget.get_label() or "")
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(self.chat.messages)
        return "\n".join(out)

    def send(self, text):
        self.chat.entry.set_text(text)
        self.chat.send_button.clicked()

    def test_streaming_stop_sources_and_new_chat(self):
        self.enable()
        server = self.fake(["qwen3.5:4b"])
        c = self.open(server.port)
        self.assertIsInstance(c.win, self.dg.CornerPanelWindow)
        self.assertEqual(c.win.anchor, "south")
        self.send("How do I change border size?")
        self.pump(lambda: c.op is None)
        self.assertIn("Hello from demiArch.", self.texts())
        self.assertIn("Read from this computer:", self.texts())
        request = [b for _, p, b in server.requests if p == "/api/chat"][0]
        self.assertEqual(request["model"], "qwen3.5:4b")
        self.assertTrue(request["stream"])
        self.assertIn("general:border_size", request["messages"][0]["content"])
        self.assertEqual({t["function"]["name"] for t in request["tools"]},
                         set(assistant.toolset.ARGS))

        server.hold_chat = True
        self.send("Tell me about displays")
        self.pump(lambda: "Assistant: Hello " in self.texts())
        c.stop_button.clicked()
        self.pump(lambda: c.op is None)
        self.assertIn("(Stopped.)", self.texts())
        server.release.set()

        c.new_chat()
        self.assertEqual(c.history, [])
        self.assertEqual(self.texts(), "")

    def test_download_requires_consent_and_supports_cancel_retry(self):
        self.enable("qwen3.5:4b")
        server = self.fake()
        c = self.open(server.port)
        self.assertIn("not set up", c.notice_text.get_text())
        self.assertTrue(c.download.get_visible())
        self.assertTrue(c.send_button.get_sensitive())
        self.assertNotIn("/api/pull", server.paths())

        server.hold_pull = True
        c.download.clicked()
        self.pump(lambda: abs(c.progress.get_fraction() - 0.4) < 0.001)
        c.stop_button.clicked()
        self.pump(lambda: c.op is None)
        self.assertIn("cancelled", c.notice_text.get_text())
        self.assertEqual(c.download.get_label(), "Retry download")

        server.release.set()
        server.hold_pull = False
        server.pull_mode = "error"
        c.download.clicked()
        self.pump(lambda: c.op is None)
        self.assertIn("download interrupted", c.notice_text.get_text())

        server.pull_mode = "ok"
        c.download.clicked()
        self.pump(lambda: c.op is None)
        self.assertEqual(c.model, "qwen3.5:4b")
        self.assertTrue(c.send_button.get_sensitive())

        # An existing model is never pulled again.
        before = server.paths().count("/api/pull")
        assistant.pull(server.port, "qwen3.5:4b", assistant.Operation(), lambda *_: None)
        self.assertEqual(server.paths().count("/api/pull"), before)

    def test_not_set_up_and_disabled(self):
        c = self.open(self.absent())
        self.assertIn("turned off", c.notice_text.get_text())
        self.enable()
        c.connect()
        self.pump(lambda: c.op is None)
        self.assertIn("not set up", c.notice_text.get_text())
        self.assertIsNone(c.model)


if __name__ == "__main__":
    unittest.main(verbosity=2)
