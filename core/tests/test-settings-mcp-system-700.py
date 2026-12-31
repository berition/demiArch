#!/usr/bin/env python3
"""Read-only MCP system information, desktop status and redaction (#700)."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HYPR = ROOT / "core/desktops/shared/hypr"
sys.path.insert(0, str(HYPR))

import mcp_redact  # noqa: E402
import mcp_system  # noqa: E402

NEW_TOOLS = [
    "get_system_info", "get_displays", "get_wallpaper_theme", "get_sound", "get_network"]
MAC = "02:11:22:33:44:55"
SERIAL = "SN-EXAMPLE-77881"
UUID = "123e4567-e89b-12d3-a456-426614174000"


def load_base_tests():
    loader = importlib.machinery.SourceFileLoader(
        "read_test_700", str(ROOT / "core/tests/test-settings-mcp-700.py"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="demiarch-system-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "root"
        self.home = self.base / "home/alice"
        self.core = self.base / "core"
        self.bin = self.base / "bin"
        for path in (self.root, self.home, self.core, self.bin):
            path.mkdir(parents=True)
        self.write(self.root, "etc/hostname", "examplehost")
        self.write(self.root, "sys/class/dmi/id/product_serial", SERIAL)
        self.write(self.root, "proc/sys/kernel/osrelease", "6.12.1-example")
        self.write(self.root, "etc/demiarch/state.conf",
                   'DEMIARCH_CHANNEL="staging"\nDEMIARCH_PROFILE="tiling"\nDEMIARCH_USER="alice"\n')
        self.write(self.root, "sys/bus/pci/devices/0000:01:00.0/class", "0x030000")
        self.write(self.root, "sys/bus/pci/devices/0000:01:00.0/vendor", "0x10de")
        driver = self.root / "sys/bus/pci/drivers/nvidia"
        driver.mkdir(parents=True)
        (self.root / "sys/bus/pci/devices/0000:01:00.0/driver").symlink_to(driver)
        self.write(self.core, "VERSION", "1.2.3\n")
        self.write(self.core, "bin/demiarch", "")
        self.write(self.core, "tools/mcp", "")
        self.write(self.core, "desktops/shared/hypr/plugins.manifest",
                   "example-plugin local local . out.so both -\n")
        self.write(self.home, ".local/share/demiarch/plugins/example-plugin.so", "")
        self.monitors = [
            {"name": "DP-1", "width": 2560, "height": 1440, "refreshRate": 143.998,
             "scale": 1.25, "x": 0, "y": 0, "transform": 0, "focused": True,
             "mirrorOf": "none", "serial": SERIAL, "description": "Alice monitor " + SERIAL},
            {"name": "HDMI-A-1", "width": 1920, "height": 1080, "refreshRate": 60,
             "scale": 1, "x": 2048, "y": 0, "transform": 1, "focused": False,
             "mirrorOf": "none", "serial": "ANOTHER-5544"},
            {"name": "DP-2", "width": 0, "height": 0, "disabled": True},
        ]
        self.log = self.base / "commands.log"
        self.command("hyprctl", [
            ("version -j", {"version": "0.57.2", "commit": UUID}),
            ("monitors all -j", self.monitors),
        ])
        self.command("pactl", [
            ("-f json list sinks", [
                {"name": "output-alice", "description": "Alice headset", "mute": False,
                 "state": "RUNNING", "volume": {"front-left": {"value_percent": "45%"}}}]),
            ("-f json list sources", [
                {"name": "input-alice", "mute": True, "state": "SUSPENDED",
                 "volume": {"mono": {"value_percent": "80%"}}}]),
            ("info", "Default Sink: output-alice\nDefault Source: input-alice\n"),
        ])
        self.command("nmcli", [
            ("-t -f STATE,CONNECTIVITY,WIFI general status", "connected:full:enabled\n"),
            ("-t -f TYPE,STATE device status", "wifi:connected\nethernet:unavailable\n"),
        ])
        account = SimpleNamespace(
            pw_name="alice", pw_dir=str(self.home), pw_gecos="Alice Example")
        env = {
            "HOME": str(self.home), "PATH": str(self.bin), "USER": "alice",
            "LOGNAME": "alice", "XDG_SESSION_TYPE": "wayland", "LANG": "en_US.UTF-8",
        }
        patches = [
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(mcp_redact.pwd, "getpwuid", return_value=account),
            mock.patch.object(mcp_redact.getpass, "getuser", return_value="alice"),
            mock.patch.object(mcp_redact.socket, "gethostname", return_value="examplehost"),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.reader = mcp_system.SystemReader(self.root, self.home, self.core)
        # The desktop mode comes from where ~/.config/hypr/mode.lua points when no choice is
        # saved, as in Settings -> Windows.
        mode_link = self.home / ".config/hypr/mode.lua"
        mode_link.parent.mkdir(parents=True)
        mode_link.symlink_to(self.core / "desktops/tiling/mode.lua")

    @staticmethod
    def write(base, name, content):
        path = Path(base) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def command(self, name, responses):
        table = {
            args: value if isinstance(value, str) else json.dumps(value)
            for args, value in responses
        }
        script = (
            "#!" + sys.executable + "\n"
            "import json, sys\n"
            "args = ' '.join(sys.argv[1:])\n"
            "with open(" + repr(str(self.log)) + ", 'a') as log:\n"
            "    log.write(" + repr(name + " ") + " + args + '\\n')\n"
            "table = json.loads(" + repr(json.dumps(table)) + ")\n"
            "if args not in table:\n"
            "    sys.exit(1)\n"
            "sys.stdout.write(table[args])\n"
        )
        path = self.write(self.bin, name, script)
        path.chmod(0o755)

    def call(self, name):
        return self.reader.call(name)


class SystemTests(Fixture):
    def test_system_info_shape(self):
        result = self.call("get_system_info")
        self.assertEqual(result, {
            "demiarch": {"version": "1.2.3", "channel": "staging"},
            "kernel": "6.12.1-example",
            "hyprland": "0.57.2",
            "session_type": "wayland",
            "desktop_mode": "tiling",
            "gpus": [{"vendor": "NVIDIA", "driver": "nvidia"}],
            "displays": {"count": 2, "resolutions": ["2560x1440", "1920x1080"],
                         "source": "hyprctl"},
            "locale": "en_US.UTF-8",
            "components": ["toolbox", "mcp", "plugin:example-plugin"],
        })

    def test_desktop_status_tools_are_read_only(self):
        self.write(self.home, ".local/state/demiarch/wallpaper-mode", "on\n")
        self.write(self.home, ".local/state/demiarch/color-scheme", "vibrant\n")
        self.write(self.home, ".local/state/demiarch/wallpaper-current",
                   str(self.home / "Pictures/family-photo.png") + "\n")
        self.write(self.home, ".config/matugen/_base.conf",
                   "#112233 = primary\n#abcdef = surface\n")
        before = sorted(str(p) for p in self.home.rglob("*"))

        displays = self.call("get_displays")
        self.assertTrue(displays["available"])
        self.assertEqual(len(displays["displays"]), 3)
        self.assertEqual(displays["displays"][1], {
            "name": "HDMI-A-1", "enabled": True, "resolution": "1920x1080",
            "refresh_rate": 60, "scale": 1, "x": 2048, "y": 0, "transform": 1,
            "focused": False, "mirror_of": None})
        self.assertFalse(displays["displays"][2]["enabled"])

        self.assertEqual(self.call("get_wallpaper_theme"), {
            "available": True, "mode": "on",
            "wallpaper": {"recorded": True, "type": "image"},
            "color_scheme": "scheme-vibrant",
            "colors": {"primary": "#112233", "surface": "#abcdef"},
            "saved_state": True})
        self.assertEqual(self.call("get_sound"), {
            "available": True,
            "outputs": {"count": 1, "default": {
                "volume_percent": 45, "muted": False, "state": "RUNNING"}},
            "inputs": {"count": 1, "default": {
                "volume_percent": 80, "muted": True, "state": "SUSPENDED"}}})
        self.assertEqual(self.call("get_network"), {
            "available": True, "state": "connected", "connectivity": "full",
            "wifi": "enabled",
            "devices": [{"type": "wifi", "state": "connected"},
                        {"type": "ethernet", "state": "unavailable"}]})
        self.assertEqual(before, sorted(str(p) for p in self.home.rglob("*")))
        self.assertEqual(set(self.log.read_text().splitlines()), {
            "hyprctl monitors all -j",
            "pactl -f json list sinks",
            "pactl -f json list sources",
            "pactl info",
            "nmcli -t -f STATE,CONNECTIVITY,WIFI general status",
            "nmcli -t -f TYPE,STATE device status",
        })

    def test_missing_binaries(self):
        os.environ["PATH"] = str(self.base / "empty")
        info = self.call("get_system_info")
        self.assertIsNone(info["hyprland"])
        self.assertEqual(info["displays"], {"count": None, "resolutions": [], "source": None})
        self.assertEqual(info["demiarch"]["version"], "1.2.3")
        for name in ("get_displays", "get_sound", "get_network"):
            result = self.call(name)
            self.assertIs(result["available"], False, (name, result))
            self.assertIn("unavailable", result["reason"])
        self.assertEqual(self.call("get_wallpaper_theme")["mode"], "custom")
        self.assertFalse((self.home / ".local/state/demiarch").exists())

        self.write(self.root, "sys/class/drm/card0-DP-1/status", "connected")
        self.write(self.root, "sys/class/drm/card0-DP-1/modes", "1920x1080\n1280x720\n")
        self.write(self.root, "sys/class/drm/card0-DP-2/status", "disconnected")
        self.assertEqual(self.call("get_system_info")["displays"], {
            "count": 1, "resolutions": ["1920x1080"], "source": "drm"})

    def test_offline_hyprland_and_failed_commands(self):
        self.command("hyprctl", [])
        self.command("Hyprland", [("--version", "Hyprland 0.57.2 built from branch example\n")])
        self.assertEqual(self.call("get_system_info")["hyprland"], "0.57.2")
        self.command("pactl", [("-f json list sinks", "not json")])
        self.assertFalse(self.call("get_sound")["available"])
        with mock.patch.object(mcp_system.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(["nmcli"], 3)):
            result = self.call("get_network")
        self.assertFalse(result["available"])

    def test_every_tool_redacts_its_result(self):
        private = (f"examplehost alice {self.home}/notes.txt {MAC} "
                   f"192.0.2.15 2001:db8::25 {SERIAL} {UUID}")
        for name, method in (
                ("get_system_info", "system_info"), ("get_displays", "displays"),
                ("get_wallpaper_theme", "wallpaper_theme"), ("get_sound", "sound"),
                ("get_network", "network")):
            with self.subTest(tool=name):
                with mock.patch.object(self.reader, method,
                                       return_value={"nested": [private, {private: private}]}):
                    output = json.dumps(self.call(name))
                self.assert_private(output)
                self.assertIn("~/notes.txt", output)
        with mock.patch.object(mcp_redact, "Redactor", side_effect=RuntimeError("failed")):
            self.assertFalse(self.call("get_system_info")["available"])

    def assert_private(self, output):
        lowered = output.lower()
        for value in ("examplehost", "alice", str(self.home).lower(), MAC, "192.0.2.15",
                      "2001:db8::25", SERIAL.lower(), UUID):
            self.assertNotIn(value, lowered, output)


class RedactionTests(Fixture):
    def setUp(self):
        super().setUp()
        self.redact = mcp_redact.Redactor(system_root=self.root, home=self.home)

    def redact_text(self, text):
        return self.redact(text)

    def assert_removed(self, text, *values):
        result = self.redact_text(text)
        for value in values:
            self.assertNotIn(value.lower(), result.lower(), result)
        return result

    def test_current_identity_and_home_paths(self):
        result = self.assert_removed(
            f"EXAMPLEHOST and examplehost.local: Alice opened {self.home}/Pictures/a.png; "
            f"alice_notes /home/bob/b.txt file:///home/alice/c.txt /Users/carol/d",
            "examplehost", "alice", "bob", "carol", str(self.home))
        self.assertIn("~/Pictures/a.png", result)
        self.assertIn("~/b.txt", result)
        self.assertIn("file://~/c.txt", result)
        self.assertEqual(self.redact_text(str(self.home)), "~")
        self.assertEqual(self.redact_text("/root/.config/app"), "~/.config/app")

    def test_custom_home_and_other_labeled_identities(self):
        self.redact.add_home("/srv/people/custom")
        self.assertEqual(self.redact_text("/srv/people/custom/file"), "~/file")
        self.assert_removed(
            'hostname=anotherhost username="bob" user=carol "host_name": "thirdhost"',
            "anotherhost", "bob", "carol", "thirdhost")

    def test_mac_addresses(self):
        variants = [MAC, MAC.upper(), MAC.replace(":", "-"), MAC.replace(":", "_"),
                    "0211.2233.4455"]
        self.assert_removed(" ".join("dev_" + v for v in variants), *variants)

    def test_ipv4_and_ipv6(self):
        values = ["192.0.2.15", "127.0.0.1", "198.51.100.0/24", "2001:db8::25",
                  "fe80::1234:5678%wlan0", "::1", "::", "2001:0db8:0000:0000:0000:0000:0000:0001",
                  "::ffff:192.0.2.20", "2001:db8:1:2::/64"]
        for value in values:
            with self.subTest(value=value):
                result = self.redact_text(f"address [{value}].")
                self.assertNotIn(value, result)
                self.assertIn("[REDACTED-IP]", result)

    def test_serials_and_hardware_ids(self):
        self.write(self.root, "sys/block/nvme0/device/serial", "DISK123456")
        self.write(self.root, "etc/machine-id", "0123456789abcdef0123456789abcdef")
        self.redact = mcp_redact.Redactor(system_root=self.root, home=self.home)
        self.assert_removed(
            f"{SERIAL} DISK123456 {UUID} 0123456789abcdef0123456789abcdef "
            'serial=UNKNOWN7788 Serial Number: "Q W 9911" '
            "fedcba9876543210fedcba9876543210",
            SERIAL, "DISK123456", UUID, "0123456789abcdef0123456789abcdef",
            "UNKNOWN7788", "Q W 9911", "fedcba9876543210fedcba9876543210")

    def test_structured_values(self):
        data = {
            "serial": 987654,
            "hostname": "otherhost",
            "items": [987654, "otherhost", {"nested": MAC}],
            "alice": "visible",
            "count": 2,
            "scale": 1.25,
            "enabled": True,
            "missing": None,
        }
        result = self.redact(data)
        output = json.dumps(result)
        for value in ("987654", "otherhost", MAC, "alice"):
            self.assertNotIn(value, output)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["scale"], 1.25)
        self.assertIs(result["enabled"], True)
        self.assertIsNone(result["missing"])
        self.assertEqual(data["serial"], 987654)

    def test_ansi_and_idempotence(self):
        text = "\x1b[31mexamplehost\x1b[0m " + MAC
        result = self.assert_removed(text, "examplehost", MAC)
        self.assertNotIn("\x1b", result)
        self.assertEqual(self.redact_text(result), result)
        self.redact.add("user", "USER")
        self.redact.add("host", "HOST")
        self.assertEqual(self.redact_text("result EXAMPLEHOST"), "result [REDACTED-HOST]")

    def test_preserves_public_system_values(self):
        text = ("demiArch 0.1.33 kernel 6.12.1-arch1-1 Hyprland 0.57.2 "
                "1920x1080 en_US.UTF-8 12:34:56 #112233 /usr/local/lib/demiarch "
                "DP-1 nvidia wayland")
        self.assertEqual(self.redact_text(text), text)


class StdioTests(unittest.TestCase):
    def test_new_tools_in_both_modes(self):
        try:
            import mcp
        except ImportError:
            self.skipTest("python-mcp not found")
        base = load_base_tests()
        with tempfile.TemporaryDirectory(prefix="demiarch-system-stdio-") as home:
            env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                       XDG_STATE_HOME=os.path.join(home, ".local/state"),
                       XDG_CACHE_HOME=os.path.join(home, ".cache"),
                       PATH=os.path.join(home, "empty"), PYTHONDONTWRITEBYTECODE="1")
            mcp_root = os.path.dirname(os.path.dirname(os.path.abspath(mcp.__file__)))
            env["PYTHONPATH"] = mcp_root + (
                os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            for args in ((), ("--allow-writes",)):
                with self.subTest(args=args):
                    proc = subprocess.Popen(
                        [sys.executable, str(HYPR / "settings-mcp.py"), *args],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, env=env)
                    client = base.Client.__new__(base.Client)
                    client.proc = proc
                    client.next_id = 1
                    try:
                        client.initialize()
                        tools = {tool["name"]: tool for tool in client.tools()["result"]["tools"]}
                        for name in NEW_TOOLS:
                            self.assertIn(name, tools)
                            annotations = tools[name].get("annotations", {})
                            self.assertTrue(annotations.get("readOnlyHint",
                                                            annotations.get("read_only_hint")))
                            self.assertIsInstance(client.call(name, {}), dict)
                        self.assertEqual("set_setting" in tools, bool(args))
                        self.assertEqual("undo" in tools, bool(args))
                        self.assertFalse(client.call("get_displays", {})["available"])
                    finally:
                        client.close()
                        for stream in (proc.stdout, proc.stderr):
                            stream.close()
            self.assertFalse(os.path.exists(
                os.path.join(home, ".local/state/demiarch/settings-mcp.log")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
