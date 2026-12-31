#!/usr/bin/env python3
# Interactive Advanced disk preview tests, reusing the planner's mock disks.
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("advanced_disks", TESTS / "test-advanced-disks-562.py")
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)

EXIT = "Exit (preview only, nothing was written)"


class AdvancedDiskUITests(unittest.TestCase):
    def setUp(self):
        self.disk = planner.AdvancedDiskTests()
        self.disk.setUp()
        self.addCleanup(self.disk.doCleanups)
        self.tmp = self.disk.base / "tmp"
        self.tmp.mkdir()

    def prepare(self, extra=None):
        d = self.disk
        d.build()
        (d.base / "machine.json").write_text(json.dumps(d.cfg))
        (d.base / "commands").write_text("")
        self.mounts = (d.root / "proc/self/mountinfo").read_bytes()
        self.before = self.snapshot()
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEMIARCH_")}
        env.update(PATH=str(d.bin) + ":/usr/sbin:/usr/bin:/sbin:/bin",
                   ADV_TEST_DIR=str(d.base), DEMIARCH_SYSROOT=str(d.root),
                   TMPDIR=str(self.tmp), TERM="dumb")
        env.update(extra or {})
        return env

    def snapshot(self):
        result = {}
        for path in sorted((self.disk.root / "dev").rglob("*")):
            if path.is_file():
                st = path.stat()
                with open(path, "rb") as f:
                    head = f.read(1024 * 1024)
                    f.seek(max(0, st.st_size - 1024 * 1024))
                    tail = f.read()
                result[str(path)] = (st.st_size, st.st_mtime_ns, head, tail)
        return result

    def check_safe(self):
        d = self.disk
        self.commands = [json.loads(line) for line in (d.base / "commands").read_text().splitlines()]
        for c in self.commands:
            allowed = (
                c[0] == "lsblk"
                or (c[0] == "sfdisk" and c[1:2] == ["--json"])
                or (c[0] == "blkid" and c[1:4] == ["-p", "-o", "export"])
                or c[0] == "mdir"
            )
            self.assertTrue(allowed, "unexpected command: " + repr(c))
        self.assertEqual(self.before, self.snapshot())
        self.assertEqual(self.mounts, (d.root / "proc/self/mountinfo").read_bytes())
        self.assertEqual(list(self.tmp.iterdir()), [], "temporary files were left behind")

    def flow(self, answers, args=None, extra=None, success=True):
        env = self.prepare(extra)
        if args is None:
            args = ["--advanced", "--dry-run", "--plain"]
        text = answers if isinstance(answers, str) else "".join(a + "\n" for a in answers)
        result = subprocess.run(["bash", str(planner.INSTALLER)] + args, env=env,
                                input=text, text=True, capture_output=True, timeout=60)
        self.check_safe()
        out = result.stdout + result.stderr
        if success:
            self.assertEqual(result.returncode, 0, out)
            self.assertIn(EXIT, result.stdout.splitlines()[-1], out)
        else:
            self.assertNotEqual(result.returncode, 0, out)
        self.output = out
        return out

    def test_alongside_suggests_largest_region_and_matches_plan(self):
        self.disk.load("multi")
        out = self.flow(["", "", "", "", "", "", ""], args=["--advanced", "--dry-run"])
        initial = out.split("How should demiArch use the free space?")[0]
        self.assertIn("Disk /dev/sda — Example Disk, serial 0000000001, 64.0 GiB, not in use", initial)
        self.assertIn("ext4, label Data", initial)
        self.assertIn("/dev/sda1 contains ext4 (possibly another Linux system)", initial)
        self.assertIn("Free space for /", out)
        self.assertRegex(out, r"1\) /dev/nvme0n1 .* \(suggested\)")
        self.assertIn("/dev/nvme0n1p1: partition 1", out)
        self.assertIn("Disk /dev/sdb", out)
        for section in ["Create:", "Format:", "Mount:", "Untouched:", "Warnings:"]:
            self.assertIn(section, out)
        review = out.split("Review the disk plan\n", 1)[1]
        review = review.split("\nReview the disk plan\nThis is a preview.")[0]
        expected = self.disk.valid("/ /dev/nvme0n1 rest\n")
        self.assertEqual(review.rstrip(), expected.rstrip())

    def test_alongside_dual_boot_with_home_and_swap(self):
        self.disk.load("dual")
        out = self.flow(["1", "1", "25GiB", "10GiB", "2GiB", "1"])
        self.assertIn("/dev/sda3 contains NTFS (possibly Windows)", out)
        self.assertIn("Turn off Windows Fast Startup", out)
        self.assertIn("/dev/sda6 -> / ", out)
        self.assertIn("/dev/sda7 -> /home (Btrfs, defaults)", out)
        self.assertIn("swap: /dev/sda8", out)
        initial = out.split("How should demiArch use the free space?")[0]
        self.assertIn("/dev/sda3 — not touched, 10.0 GiB, ntfs, label Windows", initial)
        self.assertIn("/dev/sda3: not touched, 10737418240 bytes, ntfs, label Windows", out)

    def test_manual_free_space_on_multiple_disks(self):
        self.disk.load("multi")
        # Regions: 1 = nvme0n1, 2 = sda, 3 = sdb.
        out = self.flow(["2", "4", "back", "2", "30GiB", "rest", "1", "2GiB", "3", "1"])
        self.assertIn("Use an existing partition", out)
        self.assertIn("Disk with existing partitions for /", out)
        self.assertIn("/dev/sda2: partition 2", out)
        self.assertIn("/dev/sda3 -> / ", out)
        self.assertIn("/dev/nvme0n1p1 -> /home (Btrfs, defaults)", out)
        self.assertIn("swap: /dev/sdb2", out)

    def test_root_rest_with_additional_fixed_partitions(self):
        self.disk.load("blank4k")
        out = self.flow(["1", "", "", "8GiB", "1GiB", ""])
        self.assertIn("new GPT partition table on /dev/sda", out)
        self.assertIn("(4096-byte sectors)", out)
        self.assertIn("-> /home (Btrfs, defaults)", out)
        self.assertIn("swap: /dev/sda4", out)

    def test_invalid_answers_and_layout_reprompt(self):
        out = self.flow(["9", "1", "", "abc", "10GiB", "60GiB", "10GiB", "skip",
                         "", "", "30GiB", "10GiB", "skip", ""])
        self.assertIn("Choose one of the listed numbers.", out)
        self.assertEqual(out.count("Invalid size for /."), 2)
        self.assertIn("This layout cannot be used", out)
        self.assertIn("/home does not fit in the selected free space", out)
        self.assertEqual(out.count("Advanced disk plan (dry run)"), 1)

    def test_planner_error_returns_to_editing(self):
        d = self.disk
        offset = 4194304 * 512
        d.cfg["blkid"]["/dev/sda@" + str(offset)] = {"TYPE": "ext4"}
        out = self.flow(["", "", "", "", "", "", "quit"], success=True)
        self.assertIn("This layout cannot be used", out)
        self.assertIn("contains an existing signature", out)
        self.assertNotIn("Advanced disk plan (dry run)", out)
        self.assertEqual(out.count("How should demiArch use the free space?"), 2)

    def test_back_from_review_edits_layout(self):
        out = self.flow(["1", "", "30GiB", "skip", "skip", "2",
                         "2", "", "40GiB", "10GiB", "", "skip", ""])
        self.assertEqual(out.count("Advanced disk plan (dry run)"), 2)
        first, second = out.split("Advanced disk plan (dry run)")[1:]
        self.assertIn("Size [30GiB]", first)
        self.assertNotIn("(Btrfs, defaults)", first)
        self.assertIn("-> /home (Btrfs, defaults)", second)
        self.assertIn(str(40 * planner.GIB) + " bytes, GPT type 0FC63DAF", second)

    def test_busy_disks_are_shown_but_not_offered(self):
        d = self.disk
        d.load("multi")
        d.dev("/dev/sda")["children"][0]["mountpoints"] = ["/data"]
        d.dev("/dev/nvme0n1")["mountpoints"] = ["/system"]
        out = self.flow(["1", "", "rest", "skip", "skip", ""])
        initial, choices = out.split("How should demiArch use the free space?")
        self.assertIn("in use: /dev/sda1 is mounted at /data", initial)
        self.assertIn("Unavailable: /dev/sda is in use", initial)
        root_menu = choices.split("Free space for /")[1].split("Root (/) size")[0]
        self.assertNotIn("/dev/sda", root_menu)
        self.assertNotIn("/dev/nvme0n1", root_menu)
        self.assertIn("/dev/sdb3 -> / ", out)

    def test_write_mode_requires_confirmation(self):
        hook = {"DEMIARCH_ADVANCED_TEST": "demiarch-advanced-loop-or-mock-test",
                "DEMIARCH_USER": "alex", "DEMIARCH_PASSWORD": "test-password",
                "DEMIARCH_PROFILE": "minimal"}
        answers = ["", "", "", "", "", "1", "understood", "no"]
        for args in [["--advanced"], ["--advanced", "--plain"], ["--advanced", "--yes"],
                     ["--advanced", "--no-tui"]]:
            with self.subTest(args=args):
                expected = "you typed 'no', not /dev/sda, so nothing was done"
                if "--yes" in args:
                    expected = "Advanced mode never skips its typed confirmation"
                env = self.prepare(hook)
                result = subprocess.run(
                    ["bash", str(planner.INSTALLER)] + args, env=env,
                    input="".join(x + "\n" for x in answers), text=True,
                    capture_output=True, timeout=60, start_new_session=True)
                self.check_safe()
                out = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, out)
                self.assertIn("Continue to confirmation", out)
                self.assertIn(expected, out)
                self.assertIn("Nothing on your drives was changed.", out)

    def test_end_of_input_stops(self):
        out = self.flow(["1"], args=["--advanced", "--dry-run", "--no-tui", "--yes"], success=False)
        self.assertIn("input ended", out)

    def test_existing_partition_actions_in_guided_and_plain_previews(self):
        # Interactive menus create free-space plans; saved plans can also select
        # existing partitions. Render such a plan through both preview modes.
        d = self.disk
        d.load("multi")
        planner.existing_layout(d.cfg)
        d.dev("/dev/sda3")["label"] = None
        d.cfg["blkid"]["/dev/sda3"].pop("LABEL", None)
        review = d.valid("\n".join(["/ /dev/sda1 format", "/home /dev/sda2 keep",
                                    "swap /dev/sda3 format", ""]))
        source = d.base / "review"
        source.write_text(review)
        screen = d.base / "screen"
        keys = d.base / "keys"
        keys.write_text("\n" * 30)
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEMIARCH_")}
        env.update(DEMIARCH_TUI_IN=str(keys), DEMIARCH_TUI_OUT=str(screen),
                   DEMIARCH_TUI_ROWS="200", DEMIARCH_TUI_COLS="200", TMPDIR=str(self.tmp),
                   TERM="xterm")
        script = (
            'set -euo pipefail; source "$1/advanced-disks.sh"; source "$1/advanced-disks-ui.sh"; '
            'AUI_GUIDED=$2; if (( AUI_GUIDED )); then source "$1/wizard.sh"; '
            'WIZ_STEPS=(Disks Layout Review); wiz_init; trap wiz_leave EXIT; fi; '
            'aui_show "Review the disk plan" "$(< "$3")"'
        )
        expected = [
            "/dev/sda1: format (erases) -> / (Btrfs), 26843545600 bytes, ext4, label OldRoot",
            "/dev/sda2: keep (not formatted) -> /home",
            "4294967296 bytes, ext4, label Home",
            "/dev/sda3: format (erases) -> swap (swap), 2147483648 bytes, swap, no label",
            "/dev/sda4: not touched, 2147483648 bytes, ntfs, label Windows",
        ]
        for guided in ("0", "1"):
            with self.subTest(guided=guided):
                result = subprocess.run(
                    ["bash", "-c", script, "bash", str(planner.INSTALLER.parent / "lib"),
                     guided, str(source)], env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                out = result.stdout if guided == "0" else screen.read_text(errors="replace")
                out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
                if guided == "1":
                    # Join lines wrapped by the full-screen panel.
                    out = " ".join(line.split("│")[1].strip()
                                   for line in out.splitlines() if line.count("│") >= 2)
                for line in expected:
                    self.assertIn(line, out)

    def test_guided_smoke(self):
        d = self.disk
        d.load("dual")
        keys = d.base / "keys"
        screen = d.base / "screen"
        os.mkfifo(keys)
        fd = os.open(keys, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, fd)
        env = self.prepare({"DEMIARCH_TUI_IN": str(keys), "DEMIARCH_TUI_OUT": str(screen)})
        proc = subprocess.Popen(["bash", str(planner.INSTALLER), "--advanced", "--dry-run"],
                                env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        seen = 0
        deadline = time.time() + 60
        frames = []
        while proc.poll() is None and time.time() < deadline:
            data = screen.read_text(errors="replace") if screen.exists() else ""
            parts = data.split("\x1b[H")[1:]
            if len(parts) > seen and data.endswith("\x1b[J"):
                seen = len(parts)
                frame = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", parts[-1])
                frames.append(frame)
                os.write(fd, b"\n")
            time.sleep(0.01)
        if proc.poll() is None:
            proc.kill()
        stdout, stderr = proc.communicate(timeout=10)
        out = stdout + stderr + "\n".join(frames)
        self.assertEqual(proc.returncode, 0, out)
        self.check_safe()
        all_frames = "\n".join(frames)
        self.assertIn("Disk /dev/sda", all_frames)
        self.assertIn("(suggested)", all_frames)
        self.assertIn("Create:", all_frames)
        self.assertIn("Untouched:", all_frames)
        self.assertIn("/dev/sda3 — not touched", all_frames)
        self.assertIn("/dev/sda3: not touched", all_frames)
        self.assertIn("Back to editing", frames[-1])
        self.assertIn(EXIT, stdout.splitlines()[-1:])
        self.assertIn("?1049l", screen.read_text(errors="replace"))

    def existing(self, name="single"):
        d = self.disk
        d.load(name)
        planner.existing_layout(d.cfg)

    def add_partition(self, fs, label, ptype="0fc63daf-8483-4772-8e79-3d69d8477de4", fill=False):
        d = self.disk
        disk = d.dev("/dev/sda")
        entries = d.table()["partitions"]
        n = len(disk["children"]) + 1
        start = max(e["start"] + e["size"] for e in entries)
        size = d.table()["lastlba"] + 1 - start if fill else planner.GIB // 512
        path = "/dev/sda%d" % n
        uid = str(uuid.UUID(int=0x100 + n))
        puid = str(uuid.UUID(int=0x200 + n))
        child = copy.deepcopy(disk["children"][0])
        child.update(name="sda%d" % n, kname="sda%d" % n, path=path, size=size * 512,
                     start=start, partn=n, fstype=fs, label=label, partlabel=None,
                     uuid=uid, partuuid=puid, parttype=ptype, mountpoints=[])
        child["maj:min"] = "8:%d" % (50 + n)
        disk["children"].append(child)
        entries.append({"node": path, "start": start, "size": size,
                        "type": ptype.upper(), "uuid": puid})
        d.cfg["blkid"][path] = {"TYPE": fs, "UUID": uid, "LABEL": label}
        return path

    def menu(self, out, title):
        sections = out.split("\n" + title + "\n")
        self.assertGreater(len(sections), 1, out)
        text = sections[1]
        self.assertIn("Choose [", text, out)
        return text.split("Choose [", 1)[0]

    def capture_plan(self):
        d = self.disk
        wrapper = d.bin / "bash"
        wrapper.write_text(
            "#!" + sys.executable + "\n"
            "import os, shutil, sys\n"
            "args = sys.argv[1:]\n"
            "if '--plan' in args:\n"
            "    shutil.copyfile(args[args.index('--plan') + 1], "
            "os.path.join(os.environ['ADV_TEST_DIR'], 'captured-plan'))\n"
            "os.execv('/bin/bash', ['/bin/bash'] + args)\n")
        wrapper.chmod(0o755)

    def test_existing_partition_list_and_exclusions(self):
        d = self.disk
        self.existing()
        self.add_partition("vfat", "SystemEFI", "c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
        self.add_partition("BitLocker", "EncryptedWindows")
        probed = self.add_partition("ntfs3", "ProbeOnlyWindows")
        d.dev(probed)["fstype"] = None
        recovery = self.add_partition("ext4", "RecoveryData", "de94bba4-06d1-4d40-a16a-bfd50179d6ac")
        out = self.flow(["2", "2", "quit"])
        listing = self.menu(out, "Existing partitions on /dev/sda for /")
        self.assertIn("1) /dev/sda1 — 25.0 GiB, ext4, label OldRoot", listing)
        self.assertIn("2) /dev/sda2 — 4.0 GiB, ext4, label Home", listing)
        self.assertIn("3) /dev/sda3 — 2.0 GiB, swap, label Swap", listing)
        for path in ["/dev/sda4", "/dev/sda5", "/dev/sda6", probed, recovery]:
            self.assertNotRegex(listing, re.escape(path) + r" —")
        self.assertTrue(any(c[0] == "lsblk" for c in self.commands))
        self.assertTrue(any(c[0] == "blkid" for c in self.commands))

    def test_existing_mounted_and_active_partitions_are_excluded(self):
        d = self.disk
        for kind in ["mount", "mountinfo", "swap", "holder"]:
            with self.subTest(kind=kind):
                d.load("multi")
                planner.existing_layout(d.cfg)
                part = d.dev("/dev/sda3" if kind == "swap" else "/dev/sda2")
                if kind == "mount":
                    part["mountpoints"] = ["/media/home"]
                elif kind == "mountinfo":
                    d.cfg["mounts"] = ["30 20 %s / /media/home rw - ext4 /dev/sda2 rw" % part["maj:min"]]
                elif kind == "swap":
                    d.cfg["swaps"] = ["/dev/sda3 partition 1048576 0 -2"]
                else:
                    d.put("sys/class/block/sda2/holders/md0")
                # Free regions: nvme0n1 and sdb. Disk sdb still has a reusable partition.
                out = self.flow(["2", "3", "quit"])
                listing = self.menu(out, "Existing partitions on /dev/sdb for /")
                self.assertIn("/dev/sdb1 — 2.0 GiB, xfs, label Backup", listing)
                self.assertNotIn("/dev/sda", listing)
                self.assertNotIn("Disk with existing partitions", out)
        (d.root / "sys/class/block/sda2/holders/md0").unlink()

    def test_existing_partition_actions_for_each_mount(self):
        self.existing()
        out = self.flow(["2", "2", "1", "quit"])
        root = self.menu(out, "Use /dev/sda1 for /")
        self.assertIn("1) Format — erase /dev/sda1", root)
        self.assertNotIn("Keep —", root)
        self.assertNotIn("2)", root)

        prefix = ["2", "1", "30GiB"]
        out = self.flow(prefix + ["existing", "2", "2", "quit"])
        menu = self.menu(out, "Use /dev/sda2 for /home")
        self.assertIn("1) Keep — preserve the contents of /dev/sda2", menu)
        self.assertIn("2) Format — erase /dev/sda2", menu)
        self.assertNotIn("3)", menu)

        out = self.flow(prefix + ["skip", "existing", "2", "3", "quit"])
        menu = self.menu(out, "Use /dev/sda3 for swap")
        self.assertIn("1) Keep — preserve the contents of /dev/sda3", menu)
        self.assertIn("2) Format — erase /dev/sda3", menu)
        self.assertNotIn("3)", menu)

        # Keep is not offered for a filesystem the planner cannot reuse there.
        for extra, title in [
            (["existing", "2", "3", "quit"], "Use /dev/sda3 for /home"),
            (["skip", "existing", "2", "2", "quit"], "Use /dev/sda2 for swap"),
        ]:
            with self.subTest(title=title):
                out = self.flow(prefix + extra)
                menu = self.menu(out, title)
                self.assertIn("1) Format", menu)
                self.assertNotIn("Keep —", menu)

    def test_existing_partition_format_requires_confirmation(self):
        self.existing()
        self.capture_plan()
        out = self.flow(["2", "2",
                         "1", "1", "",       # Default cancels formatting.
                         "1", "1", "back",   # Back also cancels.
                         "quit"])
        warning = self.menu(out, "Confirm formatting /dev/sda1")
        self.assertIn("Formatting /dev/sda1 — 25.0 GiB, ext4, label OldRoot, partition name OldRoot erases everything on /dev/sda1", warning)
        self.assertIn("1) Cancel, choose another partition", warning)
        self.assertIn("2) Yes, format /dev/sda1 and erase its contents", warning)
        self.assertEqual(out.count("\nConfirm formatting /dev/sda1\n"), 2)
        self.assertFalse((self.disk.base / "captured-plan").exists())

        out = self.flow(["2", "2", "1", "1", "2",
                         "existing", "2", "1", "2", "2",
                         "existing", "2", "1", "quit"])
        self.assertIn("Use /dev/sda3 for swap", out)
        warning = self.menu(out, "Confirm formatting /dev/sda2")
        self.assertIn("erases everything on /dev/sda2", warning)
        self.assertFalse((self.disk.base / "captured-plan").exists())

    def test_existing_partitions_emit_validated_plan(self):
        self.existing()
        self.capture_plan()
        out = self.flow(["2", "2", "1", "1", "2",
                         "existing", "2", "1", "1",
                         "existing", "2", "1", "1", ""])
        home = self.menu(out, "Existing partitions on /dev/sda for /home")
        self.assertNotIn("/dev/sda1", home)
        swap = self.menu(out, "Existing partitions on /dev/sda for swap")
        self.assertNotIn("/dev/sda1", swap)
        self.assertNotIn("/dev/sda2", swap)
        plan = (self.disk.base / "captured-plan").read_text()
        start = 2048 + 33 * planner.GIB // 512
        expected = ("/boot /dev/sda 1GiB start=%d\n"
                    "/ /dev/sda1 format\n"
                    "/home /dev/sda2 keep\n"
                    "swap /dev/sda3 keep\n") % start
        self.assertEqual(plan, expected)
        self.assertIn("/dev/sda1: format (erases) -> / (Btrfs)", out)
        self.assertIn("/dev/sda2: keep (not formatted) -> /home", out)

        out = self.flow(["2", "1", "25GiB",
                         "existing", "2", "2", "2", "2",
                         "existing", "2", "2", "2", "2", ""])
        plan = (self.disk.base / "captured-plan").read_text().splitlines()
        self.assertEqual(plan, [
            "/boot /dev/sda 1GiB start=%d" % start,
            "/home /dev/sda2 format",
            "swap /dev/sda3 format",
            "/ /dev/sda 25GiB start=%d" % (start + planner.GIB // 512),
        ])
        self.assertIn("Confirm formatting /dev/sda3", out)

    def test_full_disk_reuses_existing_home_and_swap(self):
        self.existing("multi")
        self.add_partition("ext4", "FullDiskData", fill=True)
        d = self.disk
        d.cfg["lsblk"]["blockdevices"] = [
            x for x in d.cfg["lsblk"]["blockdevices"] if x["path"] != "/dev/sdb"]
        self.capture_plan()
        out = self.flow(["2", "1", "30GiB",
                         "existing", "2", "2", "1",
                         "existing", "2", "2", "1", ""])
        self.assertNotIn("No free space is available", out)
        plan = (d.base / "captured-plan").read_text().splitlines()
        self.assertIn("/home /dev/sda2 keep", plan)
        self.assertIn("swap /dev/sda3 keep", plan)
        self.assertIn("/dev/sda2: keep (not formatted) -> /home", out)

    def test_full_disk_allows_existing_root_selection(self):
        self.existing()
        self.add_partition("ext4", "FullDiskData", fill=True)
        out = self.flow(["2", "", "1", "1", "2", "skip", "skip", "quit"])
        self.assertNotIn("No free space is available", out)
        self.assertIn("Confirm formatting /dev/sda1", out)
        self.assertIn("This layout cannot be used", out)
        self.assertIn("not enough unallocated space", out)

    def test_no_free_region_and_no_reusable_partitions(self):
        d = self.disk
        d.load("bitlocker")
        # Extend the last partition over the remaining disk.
        entry = d.table()["partitions"][-1]
        entry["size"] = d.table()["lastlba"] + 1 - entry["start"]
        d.dev(entry["node"])["size"] = entry["size"] * 512
        out = self.flow(["2", "quit"])
        self.assertIn("No free space is available for /.", out)

    def test_existing_partition_disk_choice_and_editing(self):
        self.existing("multi")
        self.capture_plan()
        # Free regions: nvme0n1, sda, sdb. Disks with reusable partitions: sda, sdb.
        out = self.flow(["2", "4", "1", "1", "1", "2",
                         "existing", "4", "2", "1", "1",
                         "skip", "2",
                         # Switch root back to free space; home changes to a new partition.
                         "2", "1", "30GiB", "", "1", "10GiB", "skip", ""])
        plans = (self.disk.base / "captured-plan").read_text().splitlines()
        self.assertIn("Disk with existing partitions for /", out)
        home = self.menu(out, "Existing partitions on /dev/sdb for /home")
        self.assertIn("/dev/sdb1 — 2.0 GiB, xfs, label Backup", home)
        self.assertNotIn("/dev/sda", home)
        self.assertEqual(out.count("Advanced disk plan (dry run)"), 2)
        first = out.split("Advanced disk plan (dry run)")[1]
        self.assertIn("/dev/sdb1: keep (not formatted) -> /home", first)
        second = out.split("Advanced disk plan (dry run)")[2]
        self.assertNotIn("format (erases)", second)
        self.assertNotIn("keep (not formatted)", second)
        self.assertEqual(len(plans), 3)
        self.assertTrue(plans[0].startswith("/boot /dev/nvme0n1 1GiB"))
        self.assertTrue(plans[1].startswith("/ /dev/nvme0n1 30GiB"))
        self.assertTrue(plans[2].startswith("/home /dev/nvme0n1 10GiB"))

if __name__ == "__main__":
    unittest.main(verbosity=2)
