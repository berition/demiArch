#!/usr/bin/env python3
"""Redacted local bug report drafts through the MCP server (#700, part 3)."""
import importlib.util
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops/shared/hypr"
SERVER = HYPR / "settings-mcp.py"

PRIVATE = {
    "hostname": "zephyr-workstation",
    "username": "zeldaquant",
    "home": "/home/zeldaquant/.config/private-note.txt",
    "mac": "AA:BB:CC:11:22:33",
    "ipv4": "192.0.2.44",
    "ipv6": "2001:db8::1234",
    "serial": "SERIAL-SYNTH-7788",
}
LOG_MARKER = "UNIQUE-SYNTHETIC-ONLY-IN-LOG"


def load(name, path):
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


def serve(args):
    """Run the real server with fake system data and record side effects."""
    fixture = Path(os.environ["DRAFT_TEST_ROOT"])
    server = load("draft_test_server", SERVER)
    active = [False]

    def emit(kind, value):
        sys.stderr.write("DRAFT-TEST " + json.dumps({"kind": kind, "value": value}, default=str)
                         + "\n")
        sys.stderr.flush()

    def audit(event, values):
        if not active[0]:
            return
        if event == "open":
            path, mode, flags = values
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int)
                and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writing and not isinstance(path, int):
                emit("write", os.fsdecode(path))
        elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.symlink",
                       "os.link", "os.chmod", "os.truncate"):
            emit("write", os.fsdecode(values[0]) if not isinstance(values[0], int) else "")
        elif event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                       "socket.gethostbyaddr", "socket.sendto", "socket.bind"):
            emit("network", event)
            raise RuntimeError("network access is forbidden")
        elif event == "subprocess.Popen":
            emit("process", values[1])
            raise RuntimeError("unexpected process")

    original_load = server.load_bugreport

    def load_fake():
        br = original_load()
        if getattr(br, "_test_installed", False):
            return br
        br._test_installed = True

        class FakeRunner:
            def run(self, argv, timeout=8):
                emit("collect", list(argv))
                text = os.environ.get("DRAFT_TEST_TEXT", "")
                if (os.environ.get("DRAFT_TEST_PARTIAL") == "1"
                        and argv == ["hyprctl", "configerrors"]):
                    return 1, "", "configuration unavailable for " + PRIVATE["hostname"]
                if argv[0] in ("nmcli", "bluetoothctl"):
                    return 0, "", ""
                if argv == ["hyprctl", "version"]:
                    return 0, "Hyprland 0.57.0", ""
                if argv[0] == "pacman":
                    return 0, "hyprland 0.57.0", ""
                return 0, "error: " + text + " " + LOG_MARKER, ""

        original_session = br.Session

        def session(core):
            redactor = br.Redactor(fixture / "sys")
            redactor.add(PRIVATE["hostname"], "HOST")
            redactor.add(PRIVATE["username"], "USER")
            return original_session(core, redactor, FakeRunner())

        br.Session = session
        mode = os.environ.get("DRAFT_TEST_APPROVAL", "approve")
        if mode != "real":
            def approve():
                emit("approval", mode)
                return mode == "approve"
            br.request_local_approval = approve
        original_create = br.create_draft

        def create(*a, **kw):
            active[0] = True
            try:
                return original_create(*a, **kw)
            finally:
                active[0] = False

        br.create_draft = create
        return br

    server.load_bugreport = load_fake
    sys.addaudithook(audit)
    instance = server.build_server(allow_writes="--allow-writes" in args)
    instance.run(transport="stdio")


class Client:
    def __init__(self, env, writes=False, real=False):
        flags = ["--allow-writes"] if writes else []
        if real:
            command = ["bash", str(CORE / "bin/demiarch"), "mcp", *flags]
        else:
            command = [sys.executable, "-B", str(Path(__file__).resolve()), "--server", *flags]
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env)
        self.next_id = 0
        self.closed = False
        self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "demiarch-test", "version": "0"},
        })
        self.proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        while True:
            ready, _, _ = select.select([self.proc.stdout], [], [], 30)
            if not ready:
                raise RuntimeError("MCP server timed out")
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed: " + self.proc.stderr.read())
            reply = json.loads(line)
            if reply.get("id") == self.next_id:
                return reply

    def raw(self, args, name="draft_bug_report"):
        return self.request("tools/call", {"name": name, "arguments": args})

    def call(self, args):
        reply = self.raw(args)
        if "error" in reply:
            return {"error": str(reply["error"])}
        result = reply["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            return {"error": text}
        return json.loads(text)

    def tools(self):
        return [t["name"] for t in self.request("tools/list")["result"]["tools"]]

    def close(self):
        if self.closed:
            return self.events
        self.closed = True
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        stderr = self.proc.stderr.read()
        self.proc.stdout.close()
        self.proc.stderr.close()
        self.events = [json.loads(line[len("DRAFT-TEST "):])
                       for line in stderr.splitlines() if line.startswith("DRAFT-TEST ")]
        return self.events


def arguments(**changes):
    value = {
        "description": "The bar disappears after logging in",
        "steps": ["Log in", "1. Open Settings", "Close Settings"],
        "expected": "The bar stays visible",
    }
    value.update(changes)
    return value


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-drafts-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.system = self.root / "sys"
        self.cwd = self.root / "cwd"
        for path in (self.home, self.system, self.cwd):
            path.mkdir()
        files = {
            "etc/hostname": PRIVATE["hostname"],
            "etc/os-release": 'PRETTY_NAME="Synthetic Linux"\n',
            "proc/cpuinfo": "model name : Synthetic CPU error " + PRIVATE["serial"] + "\n",
            "proc/meminfo": "MemTotal: 8388608 kB\n",
            "sys/class/dmi/id/product_serial": PRIVATE["serial"],
        }
        for name, content in files.items():
            path = self.system / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.drafts = self.home / ".local/state/demiarch/bug-reports/drafts"
        self.clients = []
        self.addCleanup(self.close_clients)

    def close_clients(self):
        for client in self.clients:
            client.close()

    def env(self, **extra):
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(("XDG_", "DEMIARCH_", "DRAFT_TEST_")):
                env.pop(key)
        for key in ("DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(key, None)
        try:
            import mcp
            mcp_root = str(Path(mcp.__file__).resolve().parent.parent)
            env["PYTHONPATH"] = mcp_root + (
                os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        except ImportError:
            pass
        env.update({
            "HOME": str(self.home),
            "USER": "zeldaquant",
            "LOGNAME": "zeldaquant",
            "DRAFT_TEST_ROOT": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "HYPRLAND_INSTANCE_SIGNATURE": "synthetic-draft-session",
        })
        env.update(extra)
        return env

    def client(self, writes=False, real=False, **extra):
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("python-mcp not found")
        client = Client(self.env(**extra), writes=writes, real=real)
        self.clients.append(client)
        return client

    def snapshot(self):
        result = {}
        for path in self.root.rglob("*"):
            rel = str(path.relative_to(self.root))
            if path.is_symlink():
                result[rel] = ("link", os.readlink(path))
            elif path.is_dir():
                result[rel] = ("dir",)
            else:
                result[rel] = ("file", path.read_bytes())
        return result

    def saved_text(self, directory=None):
        directory = directory or self.drafts
        return "\n".join(path.read_text() for path in sorted(directory.rglob("*"))
                         if path.is_file())

    def assert_safe(self, events, drafts=None):
        drafts = drafts or self.drafts
        allowed_parents = {drafts, *drafts.parents[:4]}
        # The default state path also creates ~/.local.
        allowed_parents.add(self.home / ".local")
        for event in events:
            self.assertNotIn(event["kind"], ("network", "process"), event)
            if event["kind"] == "write":
                path = Path(event["value"])
                self.assertTrue(
                    path == drafts or drafts in path.parents or path in allowed_parents,
                    event)
            if event["kind"] == "collect":
                self.assertIn(event["value"][0], {
                    "nmcli", "bluetoothctl", "hyprctl", "pacman", "systemctl", "journalctl"})

    def assert_only_drafts_changed(self, before, after, drafts=None):
        drafts = drafts or self.drafts
        changed = [name for name in set(before) | set(after)
                   if before.get(name) != after.get(name)]
        self.assertTrue(changed)
        for name in changed:
            path = self.root / name
            parent_created = (path in drafts.parents and name not in before
                              and after.get(name) == ("dir",))
            self.assertTrue(path == drafts or drafts in path.parents or parent_created, name)

    def test_each_private_data_type_is_redacted(self):
        cases = {
            "hostname": PRIVATE["hostname"] + " hostname=another-private-host",
            "username": PRIVATE["username"] + " username=anotherprivateuser",
            "home": (str(self.home) + "/private/state.txt " + PRIVATE["home"]
                     + " /home/anotherperson/secret.txt"),
            "mac": PRIVATE["mac"] + " 00-11-22-33-44-55",
            "ipv4": PRIVATE["ipv4"],
            "ipv6": PRIVATE["ipv6"] + " fe80::abcd",
            "serial": PRIVATE["serial"] + " serial=UNKNOWN-SN-9876",
        }
        secrets = {
            "hostname": [PRIVATE["hostname"], "another-private-host"],
            "username": [PRIVATE["username"], "anotherprivateuser"],
            "home": [str(self.home) + "/private", PRIVATE["home"], "/home/anotherperson"],
            "mac": [PRIVATE["mac"], "00-11-22-33-44-55"],
            "ipv4": [PRIVATE["ipv4"]],
            "ipv6": [PRIVATE["ipv6"], "fe80::abcd"],
            "serial": [PRIVATE["serial"], "UNKNOWN-SN-9876"],
        }
        for kind, text in cases.items():
            with self.subTest(kind=kind):
                client = self.client(DRAFT_TEST_TEXT=text)
                result = client.call(arguments(
                    description="Problem with " + text,
                    steps=["Open " + text],
                    expected="Works with " + text,
                    detail=True))
                events = client.close()
                self.assertEqual(result.get("status"), "draft", result)
                directory = self.home / result["draft"][2:]
                # A serial in the fake system data is expected to be removed as well.
                combined = json.dumps(result) + "\n" + unquote(unquote(json.dumps(result)))
                combined += "\n" + self.saved_text(directory.parent)
                combined = combined + "\n" + unquote(self.saved_text(directory.parent))
                for secret in secrets[kind]:
                    self.assertNotIn(secret.lower(), combined.lower())
                self.assertIn("REDACTED", combined)
                self.assert_safe(events)

    def test_default_mode_saves_only_a_private_local_draft(self):
        mode = self.home / ".local/state/demiarch/desktop-mode"
        mode.parent.mkdir(parents=True)
        mode.write_text("tiling\n")
        client = self.client()
        names = client.tools()
        self.assertIn("draft_bug_report", names)
        self.assertNotIn("set_setting", names)
        self.assertNotIn("undo", names)
        before = self.snapshot()
        result = client.call(arguments())
        self.assertEqual(result.get("status"), "draft", result)
        self.assert_only_drafts_changed(before, self.snapshot())
        drafts = list(self.drafts.iterdir())
        self.assertEqual(len(drafts), 1)
        directory = drafts[0]
        self.assertTrue(result["draft"].startswith(
            "~/.local/state/demiarch/bug-reports/drafts/"))
        for path in [self.drafts, directory, directory / "logs"]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        for path in directory.rglob("*"):
            if path.is_file():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        summary = (directory / "summary.md").read_text()
        for text in ("The bar disappears after logging in", "1. Log in", "2. Open Settings",
                     "3. Close Settings", "The bar stays visible", "Desktop mode: tiling"):
            self.assertIn(text, summary)
        self.assertEqual(result["desktop_mode"], "tiling")
        self.assertTrue(result["recent_errors"])
        for key in ("system", "desktop_mode", "diagnostics", "recent_errors", "issue_url"):
            self.assertIn(key, result)
        self.assertLess(len(json.dumps(result)), 3500)
        url = urlsplit(result["issue_url"])
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "github.com", "/berition/demiArch/issues/new"))
        query = parse_qs(url.query)
        self.assertEqual(query["title"], ["The bar disappears after logging in"])
        body = query["body"][0]
        self.assertNotIn(LOG_MARKER, body)
        self.assertNotIn("## Diagnostics", body)
        self.assertIn(LOG_MARKER, (directory / "logs/journal-user.log").read_text())
        self.assertEqual((directory / "issue-url.txt").read_text().strip(), result["issue_url"])
        events = client.close()
        self.assertEqual(events[0]["kind"], "approval")
        self.assert_safe(events)

        for name, args in (
                ("set_setting", {"key": "bar/bar_height", "value": 46}),
                ("undo", {})):
            other = self.client()
            reply = other.raw(args, name=name)
            self.assertTrue("error" in reply or reply.get("result", {}).get("isError"), reply)
            other.close()

    def test_allow_writes_uses_the_same_draft_folder_and_approval(self):
        state = self.home / "custom-state"
        drafts = state / "demiarch/bug-reports/drafts"
        client = self.client(writes=True, XDG_STATE_HOME=str(state))
        names = client.tools()
        for name in ("draft_bug_report", "set_setting", "undo"):
            self.assertIn(name, names)
        before = self.snapshot()
        result = client.call(arguments(detail=True))
        self.assertEqual(result.get("status"), "draft", result)
        self.assert_only_drafts_changed(before, self.snapshot(), drafts)
        self.assert_safe(client.close(), drafts)
        self.assertEqual(len(list(drafts.iterdir())), 1)
        self.assertFalse((state / "demiarch/settings-mcp.log").exists())
        self.assertFalse(self.drafts.exists())

        denied = self.client(writes=True, DRAFT_TEST_APPROVAL="deny")
        before = self.snapshot()
        result = denied.call(arguments())
        self.assertIn("denied", result.get("error", ""))
        self.assertEqual(before, self.snapshot())
        self.assertEqual([e["kind"] for e in denied.close()], ["approval"])

    def test_denied_or_unavailable_approval_collects_nothing(self):
        before = self.snapshot()
        for writes in (False, True):
            with self.subTest(writes=writes):
                denied = self.client(writes=writes, DRAFT_TEST_APPROVAL="deny")
                self.assertIn("denied", denied.call(arguments()).get("error", ""))
                self.assertEqual([e["kind"] for e in denied.close()], ["approval"])

                # The unmodified command fails closed when there is no desktop dialog.
                real = self.client(writes=writes, real=True)
                self.assertIn("unavailable", real.call(arguments()).get("error", ""))
                real.close()
        self.assertEqual(before, self.snapshot())

    def test_control_characters_and_invalid_input_are_refused(self):
        client = self.client()
        before = self.snapshot()
        for char in ("\x00", "\t", "\n", "\r", "\x1b", "\x7f"):
            for field in ("description", "steps", "expected"):
                with self.subTest(char=repr(char), field=field):
                    value = "before" + char + "after"
                    args = arguments(**{field: [value] if field == "steps" else value})
                    result = client.call(args)
                    self.assertIn("control characters", result.get("error", ""))
        for args in (
                {"description": "x", "steps": ["y"]},
                arguments(description=" "),
                arguments(steps=[]),
                arguments(expected=""),
                arguments(description="x" * 2001),
                arguments(description=12),
                arguments(steps="not a list")):
            with self.subTest(args=str(args)[:80]):
                self.assertIn("error", client.call(args))
        self.assertEqual(before, self.snapshot())
        events = client.close()
        self.assertEqual(events, [])

    def test_partial_collection_and_long_input(self):
        client = self.client(DRAFT_TEST_PARTIAL="1")
        result = client.call(arguments(
            description="Long problem " + "é" * 1900,
            steps=["step " + "x" * 400] * 10,
            detail=True))
        self.assertEqual(result.get("status"), "draft", result)
        self.assertTrue(result["partial"])
        self.assertTrue(any("Hyprland configuration errors" in n for n in result["notes"]))
        self.assertNotIn(PRIVATE["hostname"], json.dumps(result))
        self.assertLessEqual(len(result["issue_url"]), 2000)
        self.assertTrue(result["issue_url_shortened"])
        self.assert_safe(client.close())

        short = self.client(DRAFT_TEST_TEXT="problem " * 1000)
        result = short.call(arguments(description="Long problem " + "x" * 1900))
        self.assertEqual(result.get("status"), "draft", result)
        self.assertLess(len(json.dumps(result, ensure_ascii=False)), 3500)
        self.assert_safe(short.close())

    def test_refuses_symlinks_and_relative_state_paths(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.home / ".local/state/demiarch"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside, target_is_directory=True)
        client = self.client()
        before = self.snapshot()
        self.assertIn("symbolic link", client.call(arguments()).get("error", ""))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(client.close(), [])

        relative = self.client(XDG_STATE_HOME="relative-state")
        self.assertIn("absolute path", relative.call(arguments()).get("error", ""))
        self.assertEqual(relative.close(), [])
        self.assertEqual(before, self.snapshot())

    def test_local_approval_dialog_fails_closed(self):
        br = load("draft_unit_bugreport", HYPR / "assistant_bugreport.py")
        with mock.patch.dict(os.environ, {"DISPLAY": ":99"}):
            for code, expected in ((0, True), (1, False)):
                with mock.patch.object(br.subprocess, "run",
                                       return_value=subprocess.CompletedProcess(
                                           [], code)) as run:
                    self.assertIs(br.request_local_approval(), expected)
                    self.assertEqual(run.call_count, 1)
            with mock.patch.object(br.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 2)):
                with self.assertRaises(br.ReportError):
                    br.request_local_approval()
            with mock.patch.object(br.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired("dialog", 65)):
                with self.assertRaises(br.ReportError):
                    br.request_local_approval()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--server":
        serve(sys.argv[2:])
    else:
        unittest.main(verbosity=2)
