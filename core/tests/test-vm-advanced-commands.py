#!/usr/bin/env python3
# Offline checks for the guest shell commands rendered by the Advanced VM harness.
# Verifies every scenario's guest scripts and serial command lines with `bash -n`,
# and checks that VM.login() uses a quote-free readiness probe and recovers with Ctrl-C.
import importlib.util
import io
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vm-advanced"))
spec = importlib.util.spec_from_file_location("vm_advanced_driver", HERE / "vm-advanced" / "driver.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def scenario_fixtures():
    """Return representative (desc, disks) pairs for every scenario in driver.SCENARIOS."""
    out = {}
    for name, (base, flags) in driver.SCENARIOS.items():
        if base == "multi":
            nvme = "--nvme" in flags
            desc = {
                "scenario": name,
                "disks": [
                    {"id": "disk1", "file": "disk1.img", "serial": "ADVDISK1", "bus": "virtio",
                     "whole_untouched": False},
                    {"id": "disk2", "file": "disk2.img", "serial": "ADVDISK2",
                     "bus": "nvme" if nvme else "virtio", "whole_untouched": False},
                    {"id": "disk3", "file": "disk3.img", "serial": "ADVDISK3", "bus": "virtio",
                     "whole_untouched": True},
                ],
                "formatted": [],
                "kept_files": [["disk2", 1, "/proof/keep.bin"], ["disk2", 1, "/proof/readme.txt"]],
                "plan": ["/      {disk1}  rest", "/home  {disk2}  8GiB"],
                "windows_entry": None,
            }
            disks = {
                "disk1": "/dev/vda",
                "disk2": "/dev/nvme0n1" if nvme else "/dev/vdb",
                "disk3": "/dev/vdc",
            }
        elif base == "dualboot":
            format_root = "--format-root" in flags
            desc = {
                "scenario": name,
                "disks": [
                    {"id": "disk1", "file": "disk1.img", "serial": "ADVDISK1", "bus": "virtio",
                     "whole_untouched": False},
                ],
                "formatted": [["disk1", 4]] if format_root else [],
                "kept_files": [],
                "plan": ["/  {disk1}4  format"] if format_root else ["/  {disk1}  rest"],
                "windows_entry": {
                    "label": "Windows Boot Manager",
                    "disk": "disk1",
                    "number": 1,
                    "loader": "\\EFI\\Microsoft\\Boot\\bootmgfw.efi",
                },
            }
            disks = {"disk1": "/dev/vda"}
        else:
            raise AssertionError(f"unhandled scenario base: {base}")
        out[name] = (desc, disks)
    return out


class VMAdvancedCommandsTests(unittest.TestCase):
    def assert_bash_valid(self, script, label):
        res = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(res.returncode, 0, f"{label} failed bash -n: {res.stderr}\n---\n{script}")

    def test_all_scenarios_guest_commands_pass_bash_n(self):
        fixtures = scenario_fixtures()
        self.assertEqual(set(fixtures), set(driver.SCENARIOS))
        password = "p'w\"test$123456"

        for line_name, line in (
            ("LOGIN_READY_PROBE", driver.LOGIN_READY_PROBE),
            ("LOGIN_EXEC_BASH", driver.LOGIN_EXEC_BASH),
            ("LOGIN_BASH_PROBE", driver.LOGIN_BASH_PROBE),
            ("LOGIN_QUIET_DMESG", driver.LOGIN_QUIET_DMESG),
            ("MOUNT_SHARES_SCRIPT", driver.MOUNT_SHARES_SCRIPT),
            ("PREPARE_INSTALL_SCRIPT", driver.PREPARE_INSTALL_SCRIPT),
            ("HOME_OWNER_SCRIPT", driver.HOME_OWNER_SCRIPT),
        ):
            with self.subTest(cmd=line_name):
                self.assert_bash_valid(line, line_name)

        for name, (desc, disks) in fixtures.items():
            with self.subTest(scenario=name):
                # 9p-mounted live scripts
                for label, script in (
                    ("resolve", driver.build_resolve_script(desc)),
                    ("install", driver.build_install_script(password)),
                    ("enable_serial", driver.enable_serial(desc, disks, password)),
                ):
                    self.assert_bash_valid("#!/bin/bash\nset -euo pipefail\n" + script + "\n",
                                           f"{name}:{label}")

                # Serial inline commands (used on installed system and before 9p mount)
                inline_scripts = [
                    ("mount_shares", driver.MOUNT_SHARES_SCRIPT),
                    ("efibootmgr", "efibootmgr -v"),
                    ("fstab", driver.build_fstab_script(desc)),
                    ("home_owner", driver.HOME_OWNER_SCRIPT),
                ]
                if desc["windows_entry"]:
                    w = desc["windows_entry"]
                    cmd = ["efibootmgr", "-c", "-d", disks[w["disk"]], "-p", str(w["number"]),
                           "-L", w["label"], "-l", w["loader"]]
                    inline_scripts.append(("windows_efi", shlex.join(cmd)))
                for disk_id, number, path in desc["kept_files"]:
                    part = driver.part_name(disks[disk_id], number)
                    inline_scripts.append((f"preserved:{path}",
                                           driver.build_preserved_check_command(part, path)))

                for idx, (label, script) in enumerate(inline_scripts, start=1):
                    inline = driver.format_inline_command(script)
                    self.assertLessEqual(len(inline.encode()), 3500, f"{name}:{label} too long")
                    wrapped = driver.wrap_serial_command(inline, idx)
                    self.assert_bash_valid(wrapped, f"{name}:serial:{label}")
                    # Also validate the inner script that bash -c runs.
                    self.assert_bash_valid("set -eu -o pipefail; " + script.replace("\n", "; "),
                                           f"{name}:inner:{label}")

    def test_login_ready_probe_is_quote_free_and_safe_under_prefix_truncation(self):
        probe = driver.LOGIN_READY_PROBE
        self.assertNotIn("'", probe)
        self.assertNotIn('"', probe)
        self.assertNotIn("<<", probe)
        self.assertIsNone(re.search(r"^VMREADY$", probe, re.M),
                          "echoed probe itself must not match ^VMREADY$")

        res = subprocess.run(["bash", "--noprofile", "--norc", "-c", probe],
                             text=True, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIsNotNone(re.search(r"^VMREADY$", res.stdout, re.M), res.stdout)

        # Any prefix dropped during login/PAM must never leave bash expecting a closing quote/heredoc.
        for i in range(len(probe)):
            suffix = probe[i:]
            check = subprocess.run(["bash", "-n"], input=suffix + "\n",
                                   text=True, capture_output=True)
            self.assertNotIn("unexpected EOF while looking for matching", check.stderr,
                             f"truncated probe {suffix!r} opened an unclosed quote")

    def test_login_retries_with_ctrl_c_before_resending_probe(self):
        sent = []
        vm = driver.VM.__new__(driver.VM)
        vm.mode = "installed"
        vm.proc = type("P", (), {"stdin": io.BytesIO()})()
        vm.text = lambda: ""
        vm.check_alive = lambda: None
        vm.send = lambda line: sent.append(("send", line))
        vm.send_ctrl_c = lambda: sent.append(("ctrl_c", None))

        ready_calls = {"n": 0}

        def fake_expect(pattern, timeout, start=None):
            if pattern == r"^VMREADY$":
                ready_calls["n"] += 1
                if ready_calls["n"] == 1:
                    raise driver.Failure("timed out waiting for VMREADY")
            return None

        vm.expect = fake_expect
        old_sleep = driver.time.sleep
        driver.time.sleep = lambda _s: None
        try:
            vm.login("secret")
        finally:
            driver.time.sleep = old_sleep

        self.assertEqual(ready_calls["n"], 2)
        self.assertIn(("ctrl_c", None), sent)
        first_probe = sent.index(("send", driver.LOGIN_READY_PROBE))
        ctrl_c = sent.index(("ctrl_c", None))
        second_probe = sent.index(("send", driver.LOGIN_READY_PROBE), first_probe + 1)
        self.assertLess(first_probe, ctrl_c)
        self.assertLess(ctrl_c, second_probe)


if __name__ == "__main__":
    unittest.main(verbosity=2)
