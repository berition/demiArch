#!/usr/bin/env python3
# Compare default installer dry runs with snapshots captured before adding Advanced mode.
import difflib, json, os, re, subprocess, tempfile, unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent.parent
SNAPSHOTS = TESTS / "fixtures/simple-regression"
COMMANDS = "lsblk blkid sfdisk sgdisk wipefs mkfs mkfs.fat mkfs.btrfs mount umount swapoff swapon mkswap dd udevadm efibootmgr parted fdisk lspci systemd-detect-virt pacman ip nmcli ping curl timedatectl btrfs vgchange mdadm findmnt".split()
CASES = [
    ("single", "amd-desktop", "/dev/nvme0n1", "", []),
    ("multi", "amd-desktop", "/dev/nvme0n1 /dev/sda", "raid1", ["--yes"]),
    ("vm", "kvm-virtual-machine", "", "", ["--plain"]),
    ("refuse", "amd-laptop", "/dev/sdb", "", []),
]

def capture(case):
    _, fixture, disks, layout, extra = case
    fx = TESTS / "fixtures" / fixture
    if not disks:
        disks = "/dev/" + sorted((fx / "root/sys/block").iterdir())[0].name
    vf = fx / "virtualization"
    virt = vf.read_text().strip() if vf.exists() else "none"
    with tempfile.TemporaryDirectory() as directory:
        td = Path(directory)
        bindir = td / "bin"
        bindir.mkdir()
        mock = bindir / "mock"
        d = chr(36)
        mock.write_text("#!/bin/bash\n"
                        'line="' + d + '{0##*/}"\n'
                        'for arg in "' + d + '@"; do line+=" ' + d + 'arg"; done\n'
                        "printf '%s\\n' \"" + d + "line\" >> \"" + d + "ADV_LOG\"\n"
                        "exit 1\n")
        mock.chmod(0o755)
        for command in COMMANDS:
            (bindir / command).symlink_to(mock)
        log = td / "commands"
        log.write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEMIARCH_")}
        env.update(PATH=str(bindir) + ":/usr/bin:/bin", ADV_LOG=str(log), HOME=str(td),
                   DEMIARCH_SYSROOT=str(fx / "root"), DEMIARCH_VIRT=virt,
                   DEMIARCH_DISKS=disks, DEMIARCH_LAYOUT=layout,
                   DEMIARCH_HOSTNAME="test-machine", DEMIARCH_USER="tester",
                   DEMIARCH_TIMEZONE="UTC", DEMIARCH_LOCALE="en_US.UTF-8",
                   DEMIARCH_KEYMAP="us")
        result = subprocess.run(["bash", str(REPO / "core/install.sh"), "--dry-run"] + extra,
                                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)

        def norm(text):
            text = re.sub(r"\x1b\[[0-9;]*m", "", text)
            text = text.replace(str(REPO), "<repo>").replace(str(td), "<tmp>")
            return normalize(text)

        return (f"exit: {result.returncode}\n--- stdout ---\n{norm(result.stdout)}"
                f"--- stderr ---\n{norm(result.stderr)}"
                f"--- commands ---\n{norm(log.read_text())}")

def normalize(text):
    text = re.sub(r'GENERATED="[^"]*"', 'GENERATED="<time>"', text)
    # This warning depends on whether the test runner is the Arch ISO.
    return text.replace("warning: dry run outside the Arch ISO: a real install would refuse to start here\n", "")

class SimpleInstallRegression(unittest.TestCase):
    def check_case(self, case):
        expected = (SNAPSHOTS / (case[0] + ".txt")).read_text()
        actual = capture(case)
        if actual != expected:
            self.fail("Default installer output changed:\n" + "".join(difflib.unified_diff(
                expected.splitlines(True), actual.splitlines(True),
                fromfile="expected", tofile="actual")))

    def test_single_disk(self):
        self.check_case(CASES[0])

    def test_multiple_disks_with_yes(self):
        self.check_case(CASES[1])

    def test_plain_virtual_machine(self):
        self.check_case(CASES[2])

    def test_refused_usb_disk(self):
        self.check_case(CASES[3])

if __name__ == "__main__":
    unittest.main(verbosity=2)
