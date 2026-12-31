#!/usr/bin/env python3
# The Advanced VM harness must scrub the install password when the installation times out.
# No virtual machine is started: the guest is a stand-in that never finishes installing.
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vm-advanced"))
spec = importlib.util.spec_from_file_location("vm_advanced_driver", HERE / "vm-advanced" / "driver.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)

PASSWORD = "timeout-secret-4f1c9a"


class FakeVM:
    """A guest that echoes the password but never prints the install result."""

    cursor = 0

    def text(self):
        return "installer output " + PASSWORD + "\n"

    def send(self, text):
        pass

    def check_alive(self):
        pass

    def tail(self):
        return "last output " + PASSWORD


class PasswordScrubOnTimeout(unittest.TestCase):
    def test_timeout_scrubs_password_and_removes_control_scripts(self):
        tmp = tempfile.TemporaryDirectory(prefix="vm-advanced-scrub-")
        self.addCleanup(tmp.cleanup)
        work = os.path.join(tmp.name, "work")
        old_timeout = os.environ.get("DEMIARCH_VM_INSTALL_TIMEOUT")
        os.environ["DEMIARCH_VM_INSTALL_TIMEOUT"] = "1"

        def restore():
            if old_timeout is None:
                os.environ.pop("DEMIARCH_VM_INSTALL_TIMEOUT", None)
            else:
                os.environ["DEMIARCH_VM_INSTALL_TIMEOUT"] = old_timeout
        self.addCleanup(restore)

        def workflow(run, fw):
            run.secrets.append(PASSWORD)
            control = os.path.join(work, "control")
            os.makedirs(control, exist_ok=True)
            for name in ("install.sh", "command-1.sh"):
                with open(os.path.join(control, name), "w") as f:
                    f.write("export DEMIARCH_PASSWORD=%s\n" % PASSWORD)
            with open(os.path.join(control, "plan"), "w") as f:
                f.write("/ /dev/sda 25GiB\n")
            for name in ("serial-live.log", "serial-installed.log", "qemu.log"):
                with open(os.path.join(work, name), "w") as f:
                    f.write("login password: %s\n" % PASSWORD)
            run.stage("installing")
            run.say("INFO password " + PASSWORD)
            driver.install(run, FakeVM(), {"plan": ["/ /dev/sda 25GiB"]}, {"disk1": "/dev/sda"}, PASSWORD)

        saved = (driver.workflow, driver.expected_prompts)
        driver.workflow = workflow
        driver.expected_prompts = lambda *args: []
        try:
            args = types.SimpleNamespace(scenario="multi", workdir=work, keep=False, replace_kept=False)
            rc = driver.execute(args, ("code", "vars"))
        finally:
            driver.workflow, driver.expected_prompts = saved

        self.assertEqual(rc, 1)
        log = Path(work, "run.log").read_text()
        self.assertIn("installation timed out after 1s", log)

        control = Path(work, "control")
        left = sorted(p.name for p in control.glob("*.sh")) if control.exists() else []
        self.assertEqual(left, [], "control scripts left after the timeout")

        checked = []
        for path in sorted(Path(work).rglob("*")):
            if path.is_file() and not path.is_symlink():
                checked.append(path.relative_to(work).as_posix())
                self.assertNotIn(PASSWORD, path.read_text(errors="replace"),
                                 "password left in %s" % path.relative_to(work))
        for name in ("run.log", "status.json", "serial-live.log", "serial-installed.log", "qemu.log"):
            self.assertIn(name, checked)
        self.assertIn("[redacted]", log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
