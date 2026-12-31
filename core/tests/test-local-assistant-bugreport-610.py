#!/usr/bin/env python3
"""Local assistant bug reports (#610, part 4)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import sys
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORE = HERE.parent
HYPR = CORE / "desktops/shared/hypr"

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and shutil.which("xvfb-run") \
        and not os.environ.get("DEMIARCH_TEST_BUGREPORT_XVFB"):
    os.environ["DEMIARCH_TEST_BUGREPORT_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load("bugreport_base_tests", HERE / "test-local-assistant-610.py")
assistant = base.assistant
br = load("demiarch_bugreport_test", HYPR / "assistant_bugreport.py")

PERSONAL = {
    "password": "hunter2-synthetic",
    "token": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
    "key": "AAAAC3NzaC1lZDI1NTE5AAAAISyntheticKeyMaterial",
    "private": "SYNTHETICPRIVATEKEYDATA",
    "user": "zeldaquant",
    "home": "/home/zeldaquant",
    "other_home": "/home/anotherperson",
    "host": "zephyr-workstation",
    "email": "zelda.person@example.org",
    "ipv4": "192.0.2.44",
    "ipv6": "2001:db8::1234",
    "mac": "AA:BB:CC:11:22:33",
    "ssid": "Synthetic Hidden Network",
    "bluetooth": "Zelda Synthetic Headphones",
    "machine": "0123456789abcdef0123456789abcdef",
    "serial": "SERIAL-SYNTH-7788",
}


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.outputs = {}
        self.failures = {}

    def run(self, argv, timeout=8):
        self.calls.append(list(argv))
        key = tuple(argv)
        for pattern, result in self.failures.items():
            if pattern in " ".join(argv):
                return result
        if argv[:1] == ["nmcli"]:
            if "SSID" in argv:
                return 0, PERSONAL["ssid"] + "\n", ""
            return 0, PERSONAL["ssid"] + ":802-11-wireless\n", ""
        if argv == ["bluetoothctl", "devices"]:
            return 0, "Device " + PERSONAL["mac"] + " " + PERSONAL["bluetooth"] + "\n", ""
        if argv == ["bluetoothctl", "list"]:
            return 0, "", ""
        for pattern, result in self.outputs.items():
            if pattern in " ".join(argv):
                return 0, result, ""
        return key, "", ""  # replaced below when unmatched


class Runner(FakeRunner):
    def run(self, argv, timeout=8):
        result = super().run(argv, timeout)
        if isinstance(result[0], tuple):
            return 0, "\n".join(f"log line {i:03d} for {argv[0]}" for i in range(250)), ""
        return result


class BugBase(base.Base):
    def setUp(self):
        super().setUp()
        self.root = self.home / "sys"
        files = {
            "etc/hostname": PERSONAL["host"],
            "etc/machine-id": PERSONAL["machine"],
            "etc/os-release": 'PRETTY_NAME="Synthetic Linux"\n',
            "proc/cpuinfo": "model name : Synthetic CPU\n",
            "proc/meminfo": "MemTotal: 8388608 kB\n",
            "sys/class/dmi/id/product_serial": PERSONAL["serial"],
            "sys/bus/pci/devices/0000:01:00.0/class": "0x030000",
            "sys/bus/pci/devices/0000:01:00.0/vendor": "0x1002",
            "sys/bus/pci/devices/0000:01:00.0/device": "0x1234",
        }
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.redactor = br.Redactor(self.root, home=PERSONAL["home"], discover=False)
        self.redactor.add(PERSONAL["user"], "USER")
        for name, kind in (("etc/hostname", "HOST"), ("etc/machine-id", "ID"),
                           ("sys/class/dmi/id/product_serial", "SERIAL")):
            self.redactor.add((self.root / name).read_text(), kind)
        self.runner = Runner()
        patcher = mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "synthetic-session"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.network_attempts = []

        def blocked(*args, **kwargs):
            self.network_attempts.append((args, kwargs))
            raise AssertionError("Unexpected network access")

        # Base already restricts connections to fake servers; record any extra external process.
        self.browser = mock.patch.object(br.subprocess, "Popen", wraps=br.subprocess.Popen)
        self.popen = self.browser.start()
        self.addCleanup(self.browser.stop)

    def session(self):
        return br.Session(CORE, self.redactor, self.runner)

    def collected(self, description=""):
        s = self.session()
        self.assertTrue(s.approve())
        return s, s.collect(description)

    def synthetic_log(self):
        p = PERSONAL
        return "\n".join([
            "password=" + p["password"],
            "token value " + p["token"],
            "ssh-ed25519 " + p["key"] + " comment",
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            p["private"],
            "-----END OPENSSH PRIVATE KEY-----",
            "user session for " + p["user"],
            "opened " + p["home"] + "/notes.txt and " + p["other_home"] + "/x",
            "connected from " + p["host"],
            "mail " + p["email"],
            "addresses " + p["ipv4"] + " " + p["ipv6"],
            "interface " + p["mac"],
            "joined " + p["ssid"],
            "audio to " + p["bluetooth"],
            "machine " + p["machine"],
            "monitor " + p["serial"],
            "UNIQUE-RAW-LOG-LINE audio device stopped responding",
        ])

    def assert_clean(self, text):
        for kind, value in PERSONAL.items():
            with self.subTest(kind=kind):
                self.assertNotIn(value, text)


class RedactionTests(BugBase):
    def test_every_redaction_class(self):
        cases = {
            "password": ["password=hunter2-synthetic", '"client_secret": "multi word secret"',
                         "Authorization: Bearer abcdef123456", "--passphrase command-secret",
                         "https://login:credential@example.invalid/path"],
            "token": ["value " + PERSONAL["token"], "eyJhbGciOiJI.eyJzdWIiOiIx.abcdefghijk"],
            "key": ["ssh-ed25519 " + PERSONAL["key"] + " comment", "api_key=key-value-123"],
            "private": ["-----BEGIN RSA PRIVATE KEY-----\nSYNTHETICPRIVATEKEYDATA\n-----END RSA PRIVATE KEY-----",
                        "-----BEGIN PRIVATE KEY-----\nSYNTHETICPRIVATEKEYDATA",
                        "SYNTHETICPRIVATEKEYDATA123456\n-----END PRIVATE KEY-----"],
            "user": ["session for zeldaquant", "username=someoneelse"],
            "home": ["/home/zeldaquant/a", "/home/anotherperson/b", "/Users/macperson/c"],
            "host": ["host zephyr-workstation", "hostname=undeclared-host"],
            "email": [PERSONAL["email"]],
            "ip": [PERSONAL["ipv4"], PERSONAL["ipv6"], "fe80::abcd%wlan0", "::1"],
            "mac": [PERSONAL["mac"], "aa-bb-cc-11-22-33", "bluez_output.AA_BB_CC_11_22_33.1"],
            "ssid": ['SSID="Unlisted Cafe Wifi"; repeated Unlisted Cafe Wifi'],
            "bluetooth": ["bluetooth_name=Unlisted Speaker; Unlisted Speaker disconnected",
                          "[NEW] Device 11:22:33:44:55:66 Another Headset"],
            "machine": [PERSONAL["machine"], "machine-id=abc-machine",
                        "123e4567-e89b-12d3-a456-426614174000"],
            "serial": [PERSONAL["serial"], "serialNumber: XYZ12345",
                       '{"hardware_set":["Make|Model|TOKENSERIAL9"],"description":"Make TOKENSERIAL9"}'],
        }
        leaked = {
            "password": ["hunter2-synthetic", "multi word secret", "abcdef123456", "command-secret",
                         "login:credential"],
            "token": [PERSONAL["token"], "eyJhbGciOiJI"],
            "key": [PERSONAL["key"], "key-value-123"],
            "private": ["SYNTHETICPRIVATEKEYDATA"],
            "user": ["zeldaquant", "someoneelse"],
            "home": ["/home/zeldaquant", "/home/anotherperson", "/Users/macperson"],
            "host": ["zephyr-workstation", "undeclared-host"],
            "email": [PERSONAL["email"]],
            "ip": [PERSONAL["ipv4"], PERSONAL["ipv6"], "fe80::abcd", "::1"],
            "mac": [PERSONAL["mac"], "aa-bb-cc-11-22-33", "AA_BB_CC_11_22_33"],
            "ssid": ["Unlisted Cafe Wifi"],
            "bluetooth": ["Unlisted Speaker", "Another Headset"],
            "machine": [PERSONAL["machine"], "abc-machine", "123e4567-e89b-12d3-a456-426614174000"],
            "serial": [PERSONAL["serial"], "XYZ12345", "TOKENSERIAL9"],
        }
        for category, samples in cases.items():
            for sample in samples:
                with self.subTest(category=category, sample=sample):
                    redactor = br.Redactor(self.root, home=PERSONAL["home"], discover=False)
                    redactor.known = dict(self.redactor.known)
                    out = redactor(sample)
                    for secret in leaked[category]:
                        self.assertNotIn(secret, out)
                    self.assertEqual(redactor(out), out)

    def test_discovers_local_identity(self):
        fake = mock.Mock(pw_name="discovereduser", pw_gecos="Discovered Person", pw_dir="/srv/discovereduser")
        with mock.patch.object(br.pwd, "getpwuid", return_value=fake), \
                mock.patch.object(br.socket, "gethostname", return_value=PERSONAL["host"]):
            redactor = br.Redactor(self.root, home="/srv/discovereduser")
        out = redactor("discovereduser Discovered Person /srv/discovereduser/a "
                       + PERSONAL["host"] + " " + PERSONAL["machine"] + " " + PERSONAL["serial"])
        for value in ("discovereduser", "Discovered Person", "/srv/", PERSONAL["host"],
                      PERSONAL["machine"], PERSONAL["serial"]):
            self.assertNotIn(value, out)


class CollectionTests(BugBase):
    def test_collection_requires_confirmation(self):
        s = self.session()
        with self.assertRaises(br.ReportError):
            s.collect()
        self.assertEqual(self.runner.calls, [])
        self.assertTrue(s.approve())
        self.assertFalse(s.approve())
        report = s.collect()
        self.assertIs(report, s.report)
        with self.assertRaises(br.ReportError):
            s.collect()

    def test_cancel_runs_nothing(self):
        s = self.session()
        s.cancel()
        self.assertFalse(s.approve())
        with self.assertRaises(br.ReportError):
            s.collect()
        self.assertEqual(self.runner.calls, [])
        self.assertIsNone(s.report)

    def test_collects_requested_sources_and_only_last_200_lines(self):
        hypr = self.runtime / "hypr" / "synthetic-session"
        hypr.mkdir(parents=True)
        (hypr / "hyprland.log").write_text("\n".join(f"hypr {i}" for i in range(230)))
        self.runner.outputs["hyprctl configerrors"] = "configuration error sample"
        _, report = self.collected("No sound")
        self.assertEqual(set(report.logs), {
            "system", "hyprland-configerrors", "failed-units", "journal-user", "pipewire",
            "wireplumber", "hyprland", "networkmanager", "bluetooth"})
        system = report.logs["system"]
        for text in ("demiArch:", "Synthetic Linux", "Kernel:", "Synthetic CPU", "8.0 GiB", "0x1002:0x1234"):
            self.assertIn(text, system)
        journals = [c for c in self.runner.calls if c[0] == "journalctl"]
        self.assertEqual(len(journals), 5)
        for command in journals:
            self.assertIn("--boot", command)
            self.assertIn("--lines=200", command)
        joined = [" ".join(c) for c in journals]
        for selector in ("--user", "pipewire.service", "wireplumber.service",
                         "NetworkManager.service", "bluetooth.service"):
            self.assertTrue(any(selector in c for c in joined), selector)
        self.assertEqual(len(report.logs["journal-user"].splitlines()), 200)
        self.assertEqual(report.logs["hyprland"], "\n".join(f"hypr {i}" for i in range(30, 230)))
        self.assertEqual(report.logs["hyprland-configerrors"], "configuration error sample")

    def test_unreadable_sources_are_noted(self):
        self.runner.failures = {
            "NetworkManager.service": (1, "", "Permission denied"),
            "hyprctl configerrors": (1, "", "Hyprland is not running"),
        }
        _, report = self.collected()
        notes = "\n".join(report.notes)
        self.assertIn("Could not read NetworkManager logs: Permission denied", notes)
        self.assertIn("Could not read Hyprland configuration errors", notes)
        self.assertIn("NetworkManager", report.summary)
        self.assertIn("collection-notes", report.logs)

    def test_partial_journal_access_is_noted(self):
        original = self.runner.run

        def run(argv, timeout=8):
            code, out, err = original(argv, timeout)
            if "bluetooth.service" in " ".join(argv):
                err = "Hint: You are currently not seeing messages from other users and the system."
            return code, out, err

        self.runner.run = run
        _, report = self.collected()
        self.assertTrue(any("Bluetooth logs may be incomplete" in n for n in report.notes))

    def test_redacts_before_model_and_keeps_summary_separate(self):
        self.runner.outputs["--user"] = self.synthetic_log()
        s, report = self.collected("Contact me? My address is " + PERSONAL["email"])
        sent = []

        def summarize(messages, cancel):
            sent.append(json.dumps(messages))
            return ("The audio device stopped. " + PERSONAL["email"] + "\n"
                    "UNIQUE-RAW-LOG-LINE audio device stopped responding")

        s.summarize(report, "description " + PERSONAL["user"], summarize)
        self.assertEqual(len(sent), 1)
        self.assert_clean(sent[0])
        self.assertIn("UNIQUE-RAW-LOG-LINE", sent[0])
        self.assertNotIn("UNIQUE-RAW-LOG-LINE", report.summary)
        self.assertIn("The audio device stopped.", report.summary)
        self.assert_clean(report.summary)
        files = report.files()
        self.assertIn("summary.md", files)
        self.assertNotIn("UNIQUE-RAW-LOG-LINE", files["summary.md"])
        self.assertIn("UNIQUE-RAW-LOG-LINE", files["logs/journal-user.log"])
        for content in files.values():
            self.assert_clean(content)

    def test_fallback_without_model_and_after_model_failure(self):
        s, report = self.collected("Bluetooth stopped working")
        initial = report.summary
        self.assertIn("Bluetooth stopped working", initial)
        self.assertIn("## System", initial)
        s.summarize(report, "", None)

        def fail(messages, cancel):
            raise OSError("model unavailable")

        s.summarize(report, "", fail)
        self.assertEqual(report.summary, initial)

    def test_redacts_again_after_edits_and_saves_privately(self):
        _, report = self.collected("Problem")
        report.update("Edited: contact edited@example.net\nSSID=Another Private Wifi",
                      {"pipewire": "edited log /home/editeduser/file"})
        self.assertNotIn("edited@example.net", report.summary)
        self.assertNotIn("Another Private Wifi", report.summary)
        self.assertNotIn("/home/editeduser", report.logs["pipewire"])

        # Even if callers change fields directly, saving redacts again.
        report.summary += "\npassword=late-secret"
        directory = br.save_report(report)
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "logs").stat().st_mode), 0o700)
        saved = [p for p in directory.rglob("*") if p.is_file()]
        self.assertTrue((directory / "summary.md") in saved)
        self.assertTrue((directory / "logs/pipewire.log") in saved)
        for path in saved:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn("late-secret", path.read_text())
        self.assertNotIn("edited log", (directory / "summary.md").read_text())
        self.assertNotEqual(directory, br.save_report(report))

    def test_refuses_symlinked_save_directory(self):
        _, report = self.collected()
        target = self.home / "target"
        target.mkdir()
        base_dir = br.save_directory()
        base_dir.parent.mkdir(parents=True, exist_ok=True)
        base_dir.symlink_to(target, target_is_directory=True)
        with self.assertRaises(br.ReportError):
            br.save_report(report)
        self.assertEqual(list(target.iterdir()), [])

    def test_issue_url_contains_only_summary_and_is_limited(self):
        self.runner.outputs["pipewire.service"] = "PRIVATE-PIPEWIRE-LINE unique log content"
        _, report = self.collected("Short problem")
        report.summary += "\nnew edit: url@example.net"
        url, shortened = br.issue_url(report)
        self.assertFalse(shortened)
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ("https", "github.com", "/berition/demiArch/issues/new"))
        body = parse_qs(parts.query)["body"][0]
        self.assertIn("Short problem", body)
        self.assertNotIn("url@example.net", body)
        self.assertNotIn("PRIVATE-PIPEWIRE-LINE", body)

        report.summary = "Long problem\n" + ("詳細 & lots of text\n" * 1000)
        url, shortened = br.issue_url(report)
        self.assertTrue(shortened)
        self.assertLessEqual(len(url), br.URL_LIMIT)
        self.assertLessEqual(len(url), 2000)
        self.assertIn("shortened", parse_qs(urlsplit(url).query)["body"][0])

    def test_collection_and_preparation_do_not_use_network(self):
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network")) as connect:
            s, report = self.collected()
            s.summarize(report, "", None)
            br.issue_url(report)
            br.save_report(report)
            connect.assert_not_called()
        self.popen.assert_not_called()

    def test_real_runner_uses_argument_lists_and_honors_cancel(self):
        import threading
        cancel = threading.Event()
        runner = br.Runner(cancel)
        code, out, _ = runner.run([sys.executable, "-c", "print('synthetic')"])
        self.assertEqual((code, out.strip()), (0, "synthetic"))
        self.assertIs(self.popen.call_args.kwargs["shell"], False)
        cancel.set()
        with self.assertRaises(br.ReportError):
            runner.run([sys.executable, "-c", "print('should not run')"])

    def test_registered(self):
        self.assertIn("test-local-assistant-bugreport-610",
                      (CORE / "tests/run-all.sh").read_text().split())


class WindowTests(BugBase):
    pump = base.WindowTests.pump
    open = base.WindowTests.open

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

    def dialog(self, model=False):
        self.enable()
        if model:
            self.server = self.fake(["qwen3.5:4b"])
            window = self.open(self.server.port)
        else:
            window = self.open(self.absent())
            self.assertIsNone(window.model)
        self.assertTrue(window.report_button.get_sensitive())
        window.report_button.clicked()
        d = window.bugreport_dialog
        self.assertIsNotNone(d)
        d.session.redactor = self.redactor
        d.session.runner = self.runner
        return d

    def test_dialog_cancel_and_repeat_do_nothing(self):
        d = self.dialog()
        self.assertEqual(self.runner.calls, [])
        d.cancel_button.clicked()
        self.assertTrue(d.closed)
        self.assertFalse(d.confirm())
        self.assertEqual(self.runner.calls, [])

    def test_dialog_without_model_saves_copies_and_opens_only_on_click(self):
        self.runner.outputs["pipewire.service"] = self.synthetic_log()
        d = self.dialog()
        d.description.get_buffer().set_text("No audio after suspend")
        d.confirm_button.clicked()
        self.pump(lambda: bool(d.buffers))
        self.assertIn("No audio after suspend", d.get(d.buffers["summary"]))

        d.buffers["summary"].set_text(d.get(d.buffers["summary"]) + "\nedited person@example.com")
        d.save_button.clicked()
        saved = list(br.save_directory().glob("report-*"))
        self.assertEqual(len(saved), 1)
        self.assertNotIn("person@example.com", (saved[0] / "summary.md").read_text())
        self.assertNotIn("person@example.com", d.get(d.buffers["summary"]))

        copied = []
        with mock.patch.object(d, "_copy", side_effect=lambda text: copied.append(text) or True):
            d.buffers["pipewire"].set_text(d.get(d.buffers["pipewire"]) + "\ncopy@example.com")
            d.copy_summary_button.clicked()
            d.notebook.set_current_page(list(d.buffers).index("pipewire"))
            d.copy_log_button.clicked()
        self.assertEqual(len(copied), 2)
        self.assertIn("No audio after suspend", copied[0])
        self.assertNotIn("UNIQUE-RAW-LOG-LINE", copied[0])
        self.assertIn("UNIQUE-RAW-LOG-LINE", copied[1])
        self.assertNotIn("copy@example.com", copied[1])

        opened = []
        with mock.patch.object(d.github_button, "get_sensitive", return_value=True):
            module = br
            fake_proc = mock.Mock()
            with mock.patch.object(module.subprocess, "Popen",
                                   side_effect=lambda argv, **kw: opened.append((argv, kw)) or fake_proc):
                self.assertEqual(opened, [])
                d.github_button.clicked()
        self.assertEqual(len(opened), 1)
        argv, kw = opened[0]
        self.assertEqual(argv[0], "xdg-open")
        self.assertFalse(kw["shell"])
        self.assertTrue(argv[1].startswith(br.ISSUE_URL + "?"))
        self.assertLessEqual(len(argv[1]), 2000)
        d.close()
        self.assertIsNone(d.session.report)

    def test_dialog_with_model_sends_redacted_data(self):
        self.runner.outputs["pipewire.service"] = self.synthetic_log()
        d = self.dialog(model=True)
        d.confirm_button.clicked()
        self.pump(lambda: bool(d.buffers))
        requests = [body for _, path, body in self.server.requests if path == "/api/chat"]
        self.assertEqual(len(requests), 1)
        self.assert_clean(json.dumps(requests))
        self.assertNotIn("tools", requests[0])
        self.assertIn("Hello from demiArch.", d.get(d.buffers["summary"]))
        d.close()

    def test_closing_main_window_cancels_dialog(self):
        d = self.dialog()
        self.chat.close()
        self.assertTrue(d.closed)
        self.assertEqual(d.session.state, "cancelled")
        self.assertEqual(self.runner.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
