#!/usr/bin/env python3
"""Read-only MCP diagnostics and redacted logs (#700, part 2)."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops/shared/hypr"
sys.path.insert(0, str(HYPR))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = load("diagnostics_test_server", HYPR / "settings-mcp.py")
br, diagnostics = server.load_diagnostics()

PRIVATE = {
    "hostname": ("zephyr-workstation", "connected to zephyr-workstation"),
    "username": ("zeldaquant", "session for zeldaquant"),
    "home": ("/home/anotherperson/private.txt", "opened /home/anotherperson/private.txt"),
    "mac": ("AA:BB:CC:11:22:33", "interface AA:BB:CC:11:22:33"),
    "ipv4": ("192.0.2.44", "address 192.0.2.44"),
    "ipv6": ("2001:db8::1234", "address 2001:db8::1234"),
    "serial": ("SERIAL-SYNTH-7788", "device SERIAL-SYNTH-7788"),
    "uuid": ("123e4567-e89b-12d3-a456-426614174000",
             "identifier 123e4567-e89b-12d3-a456-426614174000"),
}


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.text = ""
        self.error = ""
        self.missing = False

    def run(self, argv, timeout=8):
        self.calls.append(list(argv))
        if self.missing:
            return 127, "", "command not found: " + argv[0]
        if argv[0] in ("nmcli", "bluetoothctl"):
            return 0, "", ""
        if self.error:
            return 1, "", self.error
        if argv[0] == "bash":
            return 1, json.dumps({
                "ready": False,
                "vainfo": self.text,
                "gpus": [{"card": "card0", "vendor": "test", "serial": "SECRET-SERIAL-55"}],
            }), ""
        return 0, self.text, ""


def serve(args):
    """Serve MCP over stdio with a fake collector for approval and permission checks."""
    original = diagnostics.Reader

    class TestReader(original):
        def __init__(self, module, core):
            runner = FakeRunner()
            runner.text = os.environ.get("DIAGNOSTICS_TEXT", "synthetic log entry")
            mode = os.environ.get("DIAGNOSTICS_APPROVAL", "approve")
            approve = None if mode == "real" else (lambda: mode == "approve")
            root = os.environ["DIAGNOSTICS_ROOT"]
            redactor = module.Redactor(root, home=os.environ["HOME"], discover=False)
            super().__init__(module, core, runner=runner, redactor=redactor,
                             approve=approve, system_root=root)

    diagnostics.Reader = TestReader
    instance = server.build_server(allow_writes="--allow-writes" in args)
    instance.run(transport="stdio")


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-diagnostics-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.root = self.base / "root"
        self.runtime = self.base / "runtime"
        self.core = self.base / "core"
        for path in (self.home, self.root, self.runtime, self.core):
            path.mkdir()
        self.write(self.root / "etc/hostname", "zephyr-workstation")
        self.write(self.root / "sys/class/dmi/id/product_serial", "SERIAL-SYNTH-7788")
        self.video = self.write(self.core / "tools/video-decode", "")
        env = {
            "HOME": str(self.home),
            "USER": "zeldaquant",
            "LOGNAME": "zeldaquant",
            "XDG_RUNTIME_DIR": str(self.runtime),
            "HYPRLAND_INSTANCE_SIGNATURE": "synthetic-session",
        }
        patched = mock.patch.dict(os.environ, os.environ.copy(), clear=False)
        patched.start()
        self.addCleanup(patched.stop)
        for key in list(os.environ):
            if key.startswith(("XDG_", "DEMIARCH_")):
                os.environ.pop(key)
        os.environ.update(env)
        self.runner = FakeRunner()
        self.approvals = []
        self.approved = True

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def approve(self):
        self.approvals.append(True)
        return self.approved

    def reader(self, real=False):
        if real:
            return diagnostics.Reader(br, self.core, approve=self.approve)
        return diagnostics.Reader(br, self.core, runner=self.runner, approve=self.approve,
                                  system_root=self.root)

    def write_logs(self, text):
        self.write(self.runtime / "hypr/synthetic-session/hyprland.log", text)
        self.write(self.runtime / "demiarch-bar/bar.log", text)
        self.write(self.home / ".local/state/demiarch/bar.log", text)
        self.write(self.home / ".local/state/demiarch/settings-mcp.log", text)

    def snapshot(self):
        return {
            str(path.relative_to(self.base)): (
                path.read_bytes() if path.is_file() and not path.is_symlink()
                else os.readlink(path) if path.is_symlink() else None)
            for path in self.base.rglob("*")
        }

    def test_log_line_limits_are_hard_capped(self):
        self.runner.text = "\n".join(f"entry {i}" for i in range(300))
        result = self.reader().read_logs("demiarch")
        self.assertEqual(result["lines"], [f"entry {i}" for i in range(280, 300)])
        self.assertTrue(result["truncated"])

        result = self.reader().read_logs("demiarch", lines=3)
        self.assertEqual(result["lines"], ["entry 297", "entry 298", "entry 299"])

        result = self.reader().read_logs("demiarch", lines=100000)
        self.assertEqual(result["limit"], 200)
        self.assertEqual(len(result["lines"]), 200)
        self.assertEqual(result["lines"][-1], "entry 299")

        self.runner.text = "\n".join("x" * 1000 for _ in range(250))
        result = self.reader().read_logs("hyprland", lines=200)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False,
                                            separators=(",", ":"))), 8000)
        self.assertTrue(result["truncated"])
        self.assertTrue(all(len(line) <= 300 for line in result["lines"]))

    def test_diagnostic_limits(self):
        self.runner.text = "\n".join(f"failed-{i}.service" for i in range(100))
        result = self.reader().run_diagnostics("failed-services")
        for name in ("failed-system", "failed-user"):
            self.assertEqual(len(result["checks"][name]["lines"]), 10)
            self.assertTrue(result["checks"][name]["truncated"])
        result = self.reader().run_diagnostics("failed-services", lines=9999)
        self.assertEqual(result["limit"], 50)
        for name in ("failed-system", "failed-user"):
            self.assertLessEqual(len(result["checks"][name]["lines"]), 50)
        self.assertLessEqual(len(json.dumps(result)), 8000)

    def test_invalid_line_counts_are_refused_before_reading(self):
        for value in (0, -1, True, "10", 1.5, None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.reader().read_logs("hyprland", lines=value)
                with self.assertRaises(ValueError):
                    self.reader().run_diagnostics(lines=value)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.approvals, [])

    def test_each_private_data_type_is_redacted_from_results_and_errors(self):
        for kind, (secret, text) in PRIVATE.items():
            with self.subTest(kind=kind):
                self.runner.text = text
                self.runner.error = ""
                self.write_logs(text)
                for source in diagnostics.LOG_SOURCES:
                    result = self.reader().read_logs(source)
                    self.assertTrue(result["available"], result)
                    self.assertNotIn(secret, json.dumps(result))
                    self.assertIn("REDACTED" if kind != "home" else "~", json.dumps(result))
                result = self.reader().run_diagnostics()
                self.assertNotIn(secret, json.dumps(result))
                self.assertNotIn("SECRET-SERIAL-55", json.dumps(result))

                self.runner.error = text
                result = self.reader().read_logs("demiarch")
                self.assertFalse(result["available"])
                self.assertNotIn(secret, json.dumps(result))
                result = self.reader().run_diagnostics()
                self.assertNotIn(secret, json.dumps(result))

    def test_fixed_sources_use_only_fixed_commands(self):
        result = self.reader().read_logs("demiarch")
        self.assertTrue(result["available"])
        journals = [call for call in self.runner.calls if call[0] == "journalctl"]
        self.assertEqual(journals[-1], br.journal(*diagnostics.UNITS.values()))

        for unit, argument in diagnostics.UNITS.items():
            with self.subTest(unit=unit):
                self.runner.calls.clear()
                self.reader().read_logs("demiarch", unit=unit)
                self.assertEqual(self.runner.calls[-1], br.journal(argument))

        self.write_logs("bar and hyprland")
        self.assertEqual(self.reader().read_logs("bar")["lines"], ["bar and hyprland"])
        self.assertEqual(self.reader().read_logs("hyprland")["lines"], ["bar and hyprland"])
        (self.runtime / "demiarch-bar/bar.log").unlink()
        self.assertEqual(self.reader().read_logs("bar")["lines"], ["bar and hyprland"])

    def test_unknown_names_and_control_characters_are_refused(self):
        bad = ["unknown", "/etc/passwd", "../bar", "bar; touch /tmp/owned",
               "$(id)", "--unit=sshd.service", "sshd.service",
               "bar\n", "bar\x00", "bar\t", "bar\x1b", "bar\x7f", "bar\x85"]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.reader().read_logs(value)
                with self.assertRaises(ValueError):
                    self.reader().read_logs("demiarch", unit=value)
                with self.assertRaises(ValueError):
                    self.reader().run_diagnostics(value)
        with self.assertRaises(ValueError):
            self.reader().read_logs("bar", unit="demiarch-ollama.service")
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.approvals, [])

    def test_denied_and_unavailable_approval_read_nothing(self):
        self.approved = False
        with self.assertRaisesRegex(br.ReportError, "denied"):
            self.reader().read_logs("demiarch")
        self.assertEqual(self.runner.calls, [])

        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        reader = diagnostics.Reader(br, self.core, runner=self.runner, system_root=self.root)
        with self.assertRaisesRegex(br.ReportError, "unavailable. No logs were returned"):
            reader.read_logs("demiarch")
        self.assertEqual(self.runner.calls, [])

    def test_healthy_failing_and_unavailable_diagnostics(self):
        self.runner.text = ""
        result = self.reader().run_diagnostics("failed-services")
        self.assertEqual(result["checks"]["failed-system"]["lines"], [])
        self.assertEqual(result["checks"]["failed-user"]["lines"], [])

        self.runner.text = "example.service loaded failed failed Example"
        result = self.reader().run_diagnostics("failed-services")
        self.assertEqual(result["checks"]["failed-user"]["lines"], [self.runner.text])

        self.runner.missing = True
        result = self.reader().run_diagnostics()
        self.assertEqual(set(result["checks"]), {
            "hyprland-configerrors", "failed-system", "failed-user", "disk", "video-decode"})
        for name, check in result["checks"].items():
            self.assertFalse(check["available"], name)

        for source in diagnostics.LOG_SOURCES:
            with self.subTest(source=source):
                result = self.reader().read_logs(source)
                self.assertFalse(result["available"], result)
                self.assertIn("reason", result)

        self.video.unlink()
        result = self.reader().run_diagnostics("video-decode")
        self.assertFalse(result["checks"]["video-decode"]["available"])

    def test_real_missing_tools_and_unreadable_or_linked_files(self):
        os.environ["PATH"] = str(self.base / "no-commands")
        result = self.reader(real=True).run_diagnostics("failed-services")
        self.assertFalse(result["checks"]["failed-system"]["available"])
        result = self.reader(real=True).read_logs("demiarch")
        self.assertFalse(result["available"])

        target = self.write(self.base / "private.txt", "not a bar log")
        link = self.runtime / "demiarch-bar/bar.log"
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        result = self.reader().read_logs("bar")
        self.assertFalse(result["available"])
        self.assertNotIn("not a bar log", json.dumps(result))

        directory = self.home / ".local/state/demiarch/settings-mcp.log"
        directory.mkdir(parents=True)
        result = self.reader().read_logs("settings-audit")
        self.assertFalse(result["available"])

    def test_reading_does_not_write(self):
        self.runner.text = "synthetic entry"
        self.write_logs("synthetic entry")
        before = self.snapshot()
        writes = []
        active = [True]

        def audit(event, args):
            if not active[0]:
                return
            if event == "open":
                path, mode, flags = args
                if ((isinstance(mode, str) and any(c in mode for c in "wax+"))
                        or (isinstance(flags, int) and flags & (
                            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))):
                    writes.append((event, str(path)))
            elif event in ("os.mkdir", "os.remove", "os.rename", "os.rmdir",
                           "os.symlink", "os.link", "os.chmod", "socket.connect"):
                writes.append((event, str(args)))

        sys.addaudithook(audit)
        try:
            self.reader().run_diagnostics()
            for source in diagnostics.LOG_SOURCES:
                self.reader().read_logs(source)
        finally:
            active[0] = False
        self.assertEqual(writes, [])
        self.assertEqual(before, self.snapshot())

    def client(self, writes=False, **extra):
        try:
            import mcp
        except ImportError:
            self.skipTest("python-mcp not found")
        base = load("diagnostics_stdio_client", HERE / "test-settings-mcp-700.py")
        env = os.environ.copy()
        env.update({
            "DIAGNOSTICS_ROOT": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(Path(mcp.__file__).resolve().parent.parent),
        })
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env.update(extra)

        # Launch the test server through the existing stdio client.
        original = base.subprocess.Popen

        def popen(command, *args, **kwargs):
            flags = ["--allow-writes"] if writes else []
            return original([sys.executable, "-B", str(Path(__file__).resolve()),
                             "--server", *flags], *args, **kwargs)

        with mock.patch.object(base.subprocess, "Popen", side_effect=popen):
            client = base.Client(env)
        self.addCleanup(client.close)
        client.initialize()
        return client

    def test_stdio_availability_in_read_only_and_write_modes(self):
        for writes in (False, True):
            with self.subTest(writes=writes):
                client = self.client(writes=writes)
                names = [tool["name"] for tool in client.tools()["result"]["tools"]]
                self.assertIn("run_diagnostics", names)
                self.assertIn("read_logs", names)
                self.assertEqual("set_setting" in names, writes)
                self.assertEqual("undo" in names, writes)
                before = self.snapshot()
                result = client.call("run_diagnostics", {"check": "failed-services"})
                self.assertTrue(result["checks"]["failed-system"]["available"], result)
                result = client.call("read_logs", {"source": "demiarch", "lines": 1000})
                self.assertEqual(result["lines"], ["synthetic log entry"])
                self.assertEqual(result["limit"], 200)

                for tool, args in (
                        ("read_logs", {"source": "bar\n"}),
                        ("read_logs", {"source": "../etc/passwd"}),
                        ("read_logs", {"source": "demiarch", "unit": "sshd.service"}),
                        ("run_diagnostics", {"check": "disk\x00"}),
                        ("run_diagnostics", {"check": "shell"})):
                    result = client.call(tool, args)
                    self.assertIn("error", result, (tool, args, result))

                for tool, args in (
                        ("read_logs", {"source": "bar", "lines": "2"}),
                        ("run_diagnostics", {"check": ["disk"]})):
                    reply = self.raw(client, tool, args)
                    self.assertTrue(
                        "error" in reply or reply.get("result", {}).get("isError") is True,
                        reply)
                self.assertEqual(before, self.snapshot())
                client.close()

    @staticmethod
    def raw(client, tool, args):
        client.send({"jsonrpc": "2.0", "id": client.next_id, "method": "tools/call",
                     "params": {"name": tool, "arguments": args}})
        client.next_id += 1
        return client.recv()

    def test_stdio_denied_and_unavailable_approval(self):
        for mode, expected in (("deny", "denied"), ("real", "unavailable")):
            with self.subTest(mode=mode):
                client = self.client(DIAGNOSTICS_APPROVAL=mode)
                result = client.call("read_logs", {"source": "demiarch"})
                self.assertIn(expected, result.get("error", ""))
                client.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--server":
        serve(sys.argv[2:])
    else:
        unittest.main(verbosity=2)
