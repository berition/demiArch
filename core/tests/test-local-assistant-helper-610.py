#!/usr/bin/env python3
"""Local assistant recovery when the settings helper is missing or fails (#610)."""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops" / "shared" / "hypr"

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and shutil.which("xvfb-run") \
        and not os.environ.get("DEMIARCH_TEST_610_HELPER_XVFB"):
    os.environ["DEMIARCH_TEST_610_HELPER_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


saved = dict(os.environ)
base = load("demiarch_helper_base", HERE / "test-local-assistant-610.py")
apps_tests = load("demiarch_helper_apps", HERE / "test-apps-assistant-live-fixes.py")
entries = load("demiarch_helper_entries", HERE / "test-local-assistant-entries-610.py")
os.environ.clear()
os.environ.update(saved)
assistant = base.assistant

MISSING = ("I can't change settings yet because a helper isn't installed. "
           "Open Apps → Local AI assistant and press Install.")


class Fixture(unittest.TestCase):
    fixture_class = None

    def setUp(self):
        self.f = self.fixture_class("runTest")
        if hasattr(self.fixture_class, "setUpClass"):
            self.fixture_class.setUpClass()
        try:
            self.f.setUp()
        except BaseException:
            self.f.doCleanups()
            raise
        self.addCleanup(self.finish_fixture)

    def finish_fixture(self):
        try:
            self.f.tearDown()
        finally:
            self.f.doCleanups()


def buttons(widget, gtk):
    if isinstance(widget, gtk.Button):
        yield widget
    if isinstance(widget, gtk.Container):
        for child in widget.get_children():
            yield from buttons(child, gtk)


class ChangeRequestTests(unittest.TestCase):
    def test_change_requests(self):
        for question in ("remove borders", "make it bigger"):
            self.assertIsNotNone(assistant.CHANGE_REQUEST.search(question), question)
        for question in ("what is X", "How do I change border size?",
                         "How can I remove borders?", "What is the volume setting?",
                         "Where is the setting to disable borders?"):
            with self.subTest(question=question):
                self.assertIsNone(assistant.CHANGE_REQUEST.search(question), question)
        source = (HYPR / "assistant.py").read_bytes()
        self.assertNotIn(b"\x08", source)


class HelperWindowTests(Fixture):
    fixture_class = base.WindowTests

    def setUp(self):
        with mock.patch.object(self.fixture_class, "stub_mcp", False):
            super().setUp()

    def setup_chat(self, kind):
        f = self.f
        f.enable()
        missing = kind == "missing"
        p = mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=missing)
        p.start()
        self.addCleanup(p.stop)
        c = f.open(f.absent())
        c.model = "qwen3.5:4b"
        c.port = 1
        if kind != "installed":
            message = ("demiarch mcp: the python-mcp package is not installed" if missing
                       else "traceback: internal server failure")
            code = f"import sys; print({message!r}, file=sys.stderr); sys.exit(1)"
            c.tools.mcp.close()
            c.tools.mcp = assistant.assistant_mcp.Client(CORE)
            c.tools.mcp.command = lambda: [sys.executable, "-c", code]
        return c

    def ask(self, c, question, use_tool=False):
        def fake_stream(port, method, path, body=None, op=None, timeout=120):
            if use_tool and not any(m.get("role") == "tool" for m in body["messages"]):
                yield {"message": {"tool_calls": [{"function": {
                    "name": "get_setting", "arguments": {"key": "general:border_size"}}}]}, "done": True}
            else:
                yield {"message": {"content": "I can't make changes."}, "done": True}
        with mock.patch.object(assistant, "stream", side_effect=fake_stream):
            self.f.send(question)
            self.f.pump(lambda: c.op is None)

    def test_missing_package_message_explains_install(self):
        c = self.setup_chat("missing")
        self.ask(c, "remove borders")
        self.assertEqual(c.history[-1]["content"], MISSING)
        self.assertIn("Assistant: " + MISSING, self.f.texts().splitlines())
        self.assertEqual(c.cards, [])

    def test_crash_message_is_plain(self):
        c = self.setup_chat("crash")
        self.ask(c, "make it bigger")
        reply = c.history[-1]["content"]
        self.assertEqual(reply, assistant.assistant_mcp.SERVER_CRASH)
        self.assertNotIn("Install", reply)
        self.assertNotIn("traceback", self.f.texts())
        self.assertIn("Assistant: " + reply, self.f.texts().splitlines())

    def test_failed_tool_call_shows_unavailable_message(self):
        c = self.setup_chat("crash")
        self.ask(c, "what is X", use_tool=True)
        self.assertEqual(c.history[-1]["content"], assistant.assistant_mcp.SERVER_CRASH)

    def test_informational_question_keeps_answer(self):
        c = self.setup_chat("missing")
        for question in ("what is X", "How do I change border size?",
                         "How can I remove borders?", "What is the volume setting?",
                         "Where is the setting to disable borders?"):
            with self.subTest(question=question):
                self.ask(c, question)
                self.assertEqual(c.history[-1]["content"], "I can't make changes.")

    def test_missing_stderr_detected_before_stopping(self):
        c = self.setup_chat("missing")
        with mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=False):
            self.assertEqual(c.tools.mcp.schemas(), [])
        self.assertEqual(c.tools.mcp.reason, "missing")

    def test_launch_notice_once_and_opens_apps(self):
        c = self.setup_chat("missing")
        self.assertEqual(self.f.texts().splitlines().count(MISSING), 1)
        c.connect()
        self.f.pump(lambda: c.op is None)
        self.assertEqual(self.f.texts().splitlines().count(MISSING), 1)
        matching = [b for b in buttons(c.win.content, self.f.Gtk)
                    if b.get_label() == "Open Apps → Local AI assistant"]
        self.assertEqual(len(matching), 1)
        self.assertTrue(matching[0].get_visible())
        with mock.patch.object(assistant.subprocess, "Popen") as popen:
            matching[0].clicked()
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0],
                         ["bash", str(HYPR / "apps.sh"), "--focus", "assistant"])

    def test_no_launch_notice_when_installed(self):
        self.setup_chat("installed")
        self.assertNotIn(MISSING, self.f.texts())

    def test_next_request_recovers_after_install(self):
        c = self.setup_chat("missing")
        self.ask(c, "remove borders")
        client = c.tools.mcp
        client.command = lambda: [sys.executable, "-c", (
            "import json, sys\n"
            "for line in sys.stdin:\n"
            " r=json.loads(line)\n"
            " if 'id' in r:\n"
            "  print(json.dumps({'jsonrpc':'2.0','id':r['id'],'result':{'tools':[]}}),flush=True)\n")]
        with mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=False):
            self.assertTrue(client.available())
        self.assertIsNone(client.failed)


class HelperAppsTests(Fixture):
    fixture_class = apps_tests.AssistantWindowTests

    def test_install_button_only_when_enabled_and_missing(self):
        f = self.f
        for enabled in (False, True):
            for missing in (False, True):
                with self.subTest(enabled=enabled, missing=missing):
                    data = {"apps": [], "assistant": {"enabled": enabled}}
                    with mock.patch.object(f.gui, "read_status", return_value=data), \
                         mock.patch.object(f.gui, "assistant_helper_missing", return_value=missing):
                        f.app.reload()
                    found = [b for b in buttons(f.app.assistant_entry, f.Gtk)
                             if b.get_label() == "Install" and b.get_visible()]
                    self.assertEqual(len(found), 1 if enabled and missing else 0)
                    if found:
                        self.assertIn(found[0], f.app.controls)

    def test_install_button_runs_install_path(self):
        f = self.f
        state = {"missing": True}
        proc = mock.Mock()
        proc.returncode = 0

        def communicate(timeout=None):
            state["missing"] = False
            return ("Settings helper is installed\n", "")
        proc.communicate.side_effect = communicate
        data = {"apps": [], "assistant": {"enabled": True}}
        with mock.patch.object(f.gui, "read_status", return_value=data), \
             mock.patch.object(f.gui, "assistant_helper_missing", side_effect=lambda: state["missing"]):
            f.app.reload()
            with mock.patch.object(f.gui.subprocess, "Popen", return_value=proc) as popen:
                f.app.assistant_install.clicked()
                self.assertTrue(f.pump(lambda: not f.app.busy))
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0][1:], ["apps", "assistant", "install"])
            self.assertIn("SUDO_ASKPASS", popen.call_args.kwargs["env"])
            self.assertIsNone(f.app.assistant_install)


class HelperInstallTests(Fixture):
    fixture_class = entries.EntryTests

    def save_enabled(self):
        f = self.f
        (f.work / "dest/etc/demiarch/local.conf").write_text("LOCAL_ASSISTANT=yes\n")
        f.flag.parent.mkdir(parents=True, exist_ok=True)
        f.flag.write_text("qwen3.5:4b\n")
        (f.work / "installed").write_text("ollama\nollama-cuda\nollama-rocm\n")
        (f.work / "dest/etc/demiarch/state.conf").write_text(
            f"DEMIARCH_PROFILE=floating\nDEMIARCH_USER={f.env['USER']}\n")

    def converge(self):
        f = self.f
        script = r'''
set -euo pipefail
# Load the real converge command without running its final invocation.
eval "$(sed '$d' "$DEMIARCH_ROOT/tools/converge")"
eval "actual_$(declare -f module_install)"
module_install() {
  case $1 in
    utilities|local-assistant) actual_module_install "$1" ;;
    *) return 0 ;;
  esac
}
desktop_finish_app_choices() { :; }
desktop_refresh_live_session() { :; }
run_hooks() { :; }
main --skip-configs
'''
        return f.run_cmd("bash", "-c", script, ok=False,
                         extra={"DEMIARCH_ROOT": str(CORE), "DEMIARCH_NO_SUDO": "1"})

    def test_converge_installs_missing_python_mcp_when_assistant_on(self):
        f = self.f
        self.save_enabled()
        result = self.converge()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(f.installs().count("install python-mcp"), 1)
        self.assertIn("python-mcp", (f.work / "installed").read_text().splitlines())
        self.assertTrue(f.flag.is_file())
        self.converge()
        self.assertEqual(f.installs().count("install python-mcp"), 1)

    def test_install_command_repairs_only_helper(self):
        f = self.f
        f.apps("install", ok=False)
        self.assertEqual(f.installs(), [])
        self.save_enabled()
        f.apps("install", "--dry-run")
        self.assertEqual(f.installs(), [])

        (f.work / "fail").touch()
        result = f.apps("install", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(f.flag.is_file())
        self.assertIn("LOCAL_ASSISTANT=yes", (f.work / "dest/etc/demiarch/local.conf").read_text())

        (f.work / "fail").unlink()
        (f.work / "log").write_text("")
        f.apps("install")
        self.assertEqual(f.installs(), ["install python-mcp"])
        self.assertIn("python-mcp", f.record.read_text().splitlines())
        f.apps("install")
        self.assertEqual(f.installs(), ["install python-mcp"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
