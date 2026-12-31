#!/usr/bin/env python3
# Advanced disk planner tests. All disks are sparse files in a temporary directory,
# and every disk command is mocked.
import copy
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent.parent
INSTALLER = REPO / "core/install.sh"
FIXTURES = json.loads((TESTS / "fixtures/advanced-disks/machines.json").read_text())
GIB = 1024 ** 3
MIB = 1024 ** 2

WRITERS = [
    "sgdisk", "gdisk", "fdisk", "cfdisk", "parted", "wipefs", "mkfs",
    "mkfs.fat", "mkfs.vfat", "mkfs.btrfs", "mkfs.ext4", "mkfs.xfs",
    "mkswap", "swapon", "swapoff", "mount", "umount", "partprobe", "partx",
    "blockdev", "dd", "vgchange", "pvcreate", "mdadm", "cryptsetup",
    "udevadm", "efibootmgr", "btrfs", "pacstrap", "arch-chroot",
    "timedatectl", "losetup", "dmsetup",
]

MOCK = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
base = Path(os.environ["ADV_TEST_DIR"])
with open(base / "commands", "a") as log:
    log.write(json.dumps([name] + args) + "\n")
cfg = json.loads((base / "machine.json").read_text())
shared = cfg.get("shared")
if shared is not None:
    import subprocess
    failure = shared.get("fail")
    images = {shared.get("direct", "")} - {""}
    if os.environ.get("DEMIARCH_SYSROOT"):
        images.add(str(Path(os.environ["DEMIARCH_SYSROOT"]) / "dev/sda1"))
    def real(tool):
        import shutil
        exe = shutil.which(tool, path="/usr/sbin:/usr/bin:/sbin:/bin")
        r = subprocess.run([exe] + args, text=True, capture_output=True)
        return r
    if name == "lsblk" and args[:2] == ["-no", "PARTTYPE"]:
        print(shared["type"])
        sys.exit(1 if failure == "lsblk" else 0)
    if name == "blkid" and args and args[-1] in (images | {"/dev/sda1"}):
        shared_probe = args[-1] in images
        if args[-1] == "/dev/sda1":
            args = args[:-1] + [str(base / "esp.img")]
        r = real("blkid")
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        if failure == "blkid" and shared_probe:
            sys.exit(4)
        sys.exit(r.returncode)
    if name == "mdir":
        dev = args[args.index("-i") + 1]
        if dev in images:
            if args == ["-i", dev, "::/"]:
                if failure == "malformed":
                    print("unreadable free space information")
                    sys.exit(0)
                if failure == "root":
                    sys.exit(1)
            if args[-1] == "::/EFI" and failure == "efi":
                sys.exit(1)
            r = real("mdir")
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            sys.exit(r.returncode)

if name == "lsblk":
    if cfg.get("lsblk_raw") is not None:
        print(cfg["lsblk_raw"])
    else:
        print(json.dumps(cfg["lsblk"]))
    sys.exit(0)
if name == "sfdisk" and len(args) == 2 and args[0] == "--json":
    table = cfg["sfdisk"].get(args[1])
    if table is None:
        print(cfg.get("sfdisk_error", "sfdisk: " + args[1] + ": does not contain a recognized partition table"), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(table))
    sys.exit(0)
if name == "blkid" and args[:3] == ["-p", "-o", "export"]:
    dev = args[-1]
    key = dev + "@" + args[args.index("--offset") + 1] if "--offset" in args else dev
    if key in cfg.get("blkid_errors", {}):
        print(cfg["blkid_errors"][key], file=sys.stderr)
        sys.exit(2)
    data = cfg["blkid"].get(key)
    if data:
        print("DEVNAME=" + dev)
        for k, v in data.items():
            print(k + "=" + str(v))
        sys.exit(0)
    sys.exit(2)
if name == "mdir":
    if args and args[0] == "-i" and Path(args[1]).name in cfg.get("windows_esp", []):
        sys.exit(0)
    sys.exit(1)
sys.exit(99)
"""


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node.get("children", []))


def guid(value):
    return uuid.UUID(value).bytes_le


def existing_layout(cfg):
    """sda1: 25 GiB root; sda2: home; sda3: swap; sda4: unselected NTFS."""
    disk = next(d for d in cfg["lsblk"]["blockdevices"] if d["path"] == "/dev/sda")
    kids, entries = [], []
    start = 2048
    for n, gib, fs, label in [(1, 25, "ext4", "OldRoot"), (2, 4, "ext4", "Home"),
                              (3, 2, "swap", "Swap"), (4, 2, "ntfs", "Windows")]:
        size = gib * GIB
        path = "/dev/sda%d" % n
        uid = str(uuid.UUID(int=0x100 + n))
        puid = str(uuid.UUID(int=0x200 + n))
        ptype = ("0657fd6d-a4ab-43c4-84e5-0933c84b4f4f" if fs == "swap"
                 else "0fc63daf-8483-4772-8e79-3d69d8477de4")
        child = copy.deepcopy(disk["children"][0])
        child.update(name="sda%d" % n, kname="sda%d" % n, path=path, size=size, start=start,
                     partn=n, fstype=fs, label=label, partlabel=label, uuid=uid, partuuid=puid,
                     parttype=ptype, mountpoints=[])
        child["maj:min"] = "8:%d" % (50 + n)
        kids.append(child)
        entries.append({"node": path, "start": start, "size": size // 512,
                        "type": ptype.upper(), "uuid": puid})
        cfg["blkid"][path] = {"TYPE": fs, "UUID": uid, "LABEL": label}
        start += size // 512
    disk["children"] = kids
    cfg["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"] = entries


class AdvancedDiskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        mock = self.bin / "mock"
        mock.write_text(MOCK)
        mock.chmod(0o755)
        for name in ["lsblk", "blkid", "sfdisk", "mdir"] + WRITERS:
            (self.bin / name).symlink_to(mock)
        self.load("single")

    def load(self, name):
        self.cfg = copy.deepcopy(FIXTURES[name])

    def dev(self, path):
        for node in walk(self.cfg["lsblk"]["blockdevices"]):
            if node["path"] == path:
                return node
        raise KeyError(path)

    def table(self, disk="/dev/sda"):
        return self.cfg["sfdisk"][disk]["partitiontable"]

    def put(self, relative, content=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def build(self):
        for node in walk(self.cfg["lsblk"]["blockdevices"]):
            self.put(node["path"].lstrip("/"))
            sysdir = self.root / "sys/class/block" / node["kname"]
            (sysdir / "holders").mkdir(parents=True, exist_ok=True)
        self.put("sys/firmware/efi/fw_platform_size", self.cfg.get("efi_bits", "64"))
        if self.cfg.get("bios"):
            (self.root / "sys/firmware/efi/fw_platform_size").unlink()
            (self.root / "sys/firmware/efi").rmdir()
        for disk in self.cfg["lsblk"]["blockdevices"]:
            if disk["type"] != "disk":
                continue
            path = disk["path"]
            with open(self.root / path.lstrip("/"), "r+b") as f:
                f.truncate(0)
                f.truncate(disk["size"])
                entry = self.cfg.get("image", {}).get(path, self.cfg["sfdisk"].get(path))
                if entry:
                    self.write_gpt(f, disk, entry["partitiontable"])
                change = self.cfg.get("corrupt", {}).get(path)
                if change == "hybrid":
                    f.seek(462)
                    f.write(bytes.fromhex("00000000070000000100000001000000"))
                elif change == "backup":
                    f.seek(-disk["log-sec"], 2)
                    f.write(b"XXXXXXXX")
                elif change == "primary":
                    f.seek(disk["log-sec"] + 16)
                    f.write(b"XXXX")
                elif change == "data":
                    f.seek(0)
                    f.write(b"old data")
                if path in self.cfg.get("backup_tests", {}):
                    self.write_gpt(f, disk, self.cfg["backup_tests"][path])
                    f.seek(0)
                    f.write(bytes(MIB))
        mounts = ["20 1 0:1 / / rw - overlay overlay rw"] + self.cfg.get("mounts", [])
        self.put("proc/self/mountinfo", "\n".join(mounts) + "\n")
        self.put("proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n" +
                 "".join(line + "\n" for line in self.cfg.get("swaps", [])))

    def write_gpt(self, f, disk, table):
        ss = disk["log-sec"]
        if table["label"] != "gpt":
            return
        total = disk["size"] // ss
        count = self.cfg.get("gpt_entries", {}).get(disk["path"], 128)
        sectors = (count * 128 + ss - 1) // ss
        first = 2 + sectors
        last = total - 2 - sectors
        entries = bytearray(count * 128)
        pattern = "p" if disk["path"][-1].isdigit() else ""
        for part in table.get("partitions", []):
            number = int(part["node"][len(disk["path"] + pattern):])
            off = (number - 1) * 128
            entries[off:off + 16] = guid(part["type"])
            entries[off + 16:off + 32] = guid(part["uuid"])
            struct.pack_into("<QQ", entries, off + 32, part["start"], part["start"] + part["size"] - 1)

        def header(current, other, location):
            h = bytearray(ss)
            struct.pack_into("<8sIIIIQQQQ16sQIII", h, 0, b"EFI PART", 0x10000, 92, 0, 0,
                             current, other, first, last, guid(table["id"]), location,
                             count, 128, zlib.crc32(entries))
            struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
            return h

        mbr = bytearray(512)
        mbr[450] = 0xEE
        mbr[510:512] = b"\x55\xaa"
        f.seek(0); f.write(mbr)
        f.seek(ss); f.write(header(1, total - 1, 2))
        f.seek(2 * ss); f.write(entries)
        backup_entries = total - 1 - sectors
        f.seek(backup_entries * ss); f.write(entries)
        f.seek((total - 1) * ss); f.write(header(total - 1, 1, backup_entries))

    def run_plan(self, plan=None, args=None, env_extra=None):
        if plan is None:
            plan = "/ /dev/sda rest\n"
        self.build()
        (self.base / "machine.json").write_text(json.dumps(self.cfg))
        (self.base / "commands").write_text("")
        planfile = self.base / "plan with spaces"
        planfile.write_text(plan)
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEMIARCH_")}
        env.update(PATH=str(self.bin) + ":/usr/sbin:/usr/bin:/sbin:/bin",
                   ADV_TEST_DIR=str(self.base), DEMIARCH_SYSROOT=str(self.root))
        env.update(env_extra or {})
        if args is None:
            args = ["--advanced", "--dry-run", "--plan", str(planfile)]
        result = subprocess.run(["bash", str(INSTALLER)] + args, env=env,
                                stdin=subprocess.DEVNULL, text=True, capture_output=True)
        self.commands = [json.loads(line) for line in (self.base / "commands").read_text().splitlines()]
        for command in self.commands:
            allowed = (
                command[0] == "lsblk"
                or (command[0] == "sfdisk" and command[1:2] == ["--json"])
                or (command[0] == "blkid" and command[1:4] == ["-p", "-o", "export"])
                or command[0] == "mdir"
            )
            self.assertTrue(allowed, "unexpected command: " + repr(command))
        return result

    def valid(self, plan=None, **kwargs):
        result = self.run_plan(plan, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
        self.assertIn("Dry run: nothing was changed.", result.stdout)
        return result.stdout

    def invalid(self, message, plan=None, **kwargs):
        result = self.run_plan(plan, **kwargs)
        self.assertNotEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
        self.assertIn(message, result.stderr, result.stdout + "\n" + result.stderr)
        self.assertNotIn("Disk commands, in order:", result.stdout)
        return result

    def test_single_disk(self):
        out = self.valid()
        self.assertIn("/dev/sda2: partition 2, sectors 4194304-6291455", out)
        self.assertIn("/dev/sda3: partition 3, sectors 6291456-", out)
        self.assertIn("C12A7328-F81F-11D2-BA4B-00A0C93EC93B", out)
        for section in ["Create:", "Format:", "Mount:", "Untouched:", "Warnings:"]:
            self.assertIn(section, out)
        self.assertIn("/dev/sda1: 2146435072 bytes", out)
        self.assertIn("sfdisk --append --wipe never --wipe-partitions never /dev/sda", out)
        self.assertIn("efibootmgr --create --disk /dev/sda --part 2", out)
        self.assertLess(out.index("mkfs.fat"), out.index("mkfs.btrfs"))
        self.assertLess(out.index("mkfs.btrfs"), out.index("btrfs subvolume create"))

    def test_blank_disk_creates_gpt(self):
        self.load("blank")
        out = self.valid()
        self.assertIn("new GPT partition table on /dev/sda", out)
        self.assertIn("printf 'label: gpt\\n1 : start=2048, size=2097152", out)
        self.assertNotIn("--append", out)
        self.assertNotIn("wipefs", out)

    def test_too_small_region(self):
        self.load("small")
        self.invalid("not enough unallocated space")

    def test_does_not_join_separate_free_regions(self):
        self.load("split")
        self.invalid("not enough unallocated space")

    def test_multi_disk_nvme_home_and_swap(self):
        self.load("multi")
        out = self.valid("/ /dev/nvme0n1 rest\n/home /dev/sda 8GiB\nswap /dev/sda 2GiB\n")
        self.assertIn("/dev/nvme0n1p1: partition 1", out)
        self.assertIn("/dev/nvme0n1p2: partition 2", out)
        self.assertIn("-> /home (Btrfs, defaults)", out)
        self.assertIn("swap: /dev/sda3", out)
        self.assertIn("add UUID entry for /dev/sda3 to /mnt/etc/fstab as swap (enabled at next boot)", out)
        self.assertNotIn("swapon", out)
        untouched = out.split("Disk /dev/sdb")[1].split("Firmware boot entry:")[0]
        self.assertIn("entire disk:", untouched)
        self.assertNotIn("/dev/sdb", out.split("Disk commands, in order:")[1])

    def test_dual_boot_warnings(self):
        self.load("dual")
        self.cfg["windows_esp"] = ["sda1"]
        out = self.valid()
        self.assertIn("contains NTFS (possibly Windows)", out)
        self.assertIn("contains Windows boot files", out)
        self.assertIn("Microsoft reserved or Windows recovery", out)
        self.assertIn("possibly another Linux system", out)
        self.assertIn("Fast Startup", out)
        commands = out.split("Disk commands, in order:")[1]
        for number in range(1, 5):
            self.assertNotIn("/dev/sda" + str(number) + " ", commands)
            self.assertNotIn("/dev/sda" + str(number) + "\n", commands)
        self.assertIn("/dev/sda5: partition 5", out)

    def test_bitlocker_warning(self):
        self.load("bitlocker")
        out = self.valid()
        self.assertIn("contains BitLocker", out)
        self.assertIn("Save your BitLocker recovery key", out)

    def test_mounted_partition(self):
        self.dev("/dev/sda1")["mountpoints"] = ["/media/data"]
        self.invalid("/dev/sda is in use: /dev/sda1 is mounted")

    def test_mountinfo_detects_mount_missing_from_lsblk(self):
        self.cfg["mounts"] = ["30 20 8:1 / /media/data rw - ext4 /dev/sda1 rw"]
        self.invalid("/dev/sda1 is mounted at /media/data")

    def test_active_swap(self):
        self.load("swap")
        self.cfg["swaps"] = ["/dev/sda1 partition 1048576 0 -2"]
        self.invalid("/dev/sda1 is active swap")

    def test_stacked_devices(self):
        for kind in ["lvm", "crypt", "raid1"]:
            with self.subTest(kind=kind):
                self.load("single")
                child = copy.deepcopy(self.dev("/dev/sda1"))
                child.update(name="dm-0", kname="dm-0", path="/dev/dm-0", type=kind,
                             uuid=None, fstype=None, **{"maj:min": "253:0"})
                self.dev("/dev/sda1")["children"] = [child]
                self.invalid("is used by " + kind)

    def test_sysfs_holder(self):
        self.put("sys/class/block/sda1/holders/md0")
        self.invalid("is held by /dev/md0")

    def test_whole_disk_encryption(self):
        self.cfg["blkid"]["/dev/sda"] = {"TYPE": "crypto_LUKS", "UUID": "aaaa"}
        self.invalid("directly on the whole disk")

    def test_usb_readonly_and_live(self):
        for change, message in [
            ({"tran": "usb"}, "USB drive"),
            ({"rm": True}, "removable drive"),
            ({"ro": True}, "read-only"),
        ]:
            with self.subTest(change=change):
                self.load("single")
                self.dev("/dev/sda").update(change)
                self.invalid(message)
        self.load("single")
        (self.root / "run/archiso").mkdir(parents=True)
        self.cfg["mounts"] = ["30 20 8:1 / /run/archiso/bootmnt ro - iso9660 /dev/sda1 ro"]
        self.invalid("live installer media")
        self.cfg["mounts"] = []
        self.invalid("cannot identify the live installer media")

    def test_duplicate_assignments_and_protected_partitions(self):
        self.load("dual")
        alias = self.root / "dev/disk/by-id/root"
        alias.parent.mkdir(parents=True, exist_ok=True)
        self.build()
        alias.symlink_to("../../sda4")
        self.invalid("duplicate assignment", "/ /dev/sda rest\n/ /dev/sda 20GiB\n")
        self.invalid("duplicate assignment", "/ /dev/sda rest\n/home /dev/sda 2GiB\n/home /dev/disk/by-id/root 2GiB\n")
        for part, message in [
            ("/dev/sda1", "refusing to format EFI"),
            ("/dev/sda2", "refusing to format Microsoft reserved"),
            ("/dev/sda4", "/dev/sda4 is not a whole disk; use the whole disk for a new partition, or write <mount point> /dev/sda4 format or keep to use this partition"),
            ("/dev/disk/by-id/root", "/dev/sda4 is not a whole disk; use the whole disk for a new partition, or write <mount point> /dev/sda4 format or keep to use this partition"),
        ]:
            with self.subTest(part=part):
                self.invalid(message, "/ " + part + " rest\n")
        self.load("bitlocker")
        self.invalid("refusing to format /dev/sda3", "/ /dev/sda rest\n/home /dev/sda3 2GiB\n")

    def test_plan_refuses_ntfs_and_bitlocker_targets(self):
        for fs in ("ntfs", "ntfs3", "BitLocker"):
            # Cover filesystems reported by both tools and those found only by blkid.
            for cached in (True, False):
                for action in ("/ /dev/sda1 format", "/home /dev/sda1 keep"):
                    with self.subTest(fs=fs, cached=cached, action=action):
                        self.load("single")
                        existing_layout(self.cfg)
                        self.dev("/dev/sda1")["fstype"] = fs if cached else None
                        self.cfg["blkid"]["/dev/sda1"]["TYPE"] = fs
                        plan = action + "\n"
                        if not action.startswith("/ "):
                            plan = "/ /dev/sda 25GiB\n" + plan
                        modes = [{}]
                        if action == "/ /dev/sda1 format":
                            modes.append({
                                "args": ["--advanced", "--no-tui", "--plan",
                                         str(self.base / "plan with spaces")],
                                "env_extra": {
                                    "DEMIARCH_ADVANCED_TEST": "demiarch-advanced-loop-or-mock-test",
                                    "DEMIARCH_USER": "alex",
                                    "DEMIARCH_PASSWORD": "test-password",
                                    "DEMIARCH_PROFILE": "minimal"},
                            })
                        for kwargs in modes:
                            result = self.invalid("/dev/sda1", plan, **kwargs)
                            self.assertIn(fs, result.stderr)
                            self.assertIn("contains " + fs, result.stderr)
                            self.assertIn("Nothing on your drives was changed.", result.stderr)
                            for command in self.commands:
                                self.assertNotIn(command[0], WRITERS, command)
                            self.assertTrue(any(c[0] == "blkid" and c[-1] == "/dev/sda1"
                                                for c in self.commands))

    def test_existing_partition_parser_refusals(self):
        self.load("multi")
        existing_layout(self.cfg)
        root = "/ /dev/sda1 format"
        plan = lambda text: (text + "|").replace("|", "\n")
        cases = [
            ("/ /dev/sda1 keep", "root (/) must use format; it cannot be kept"),
            (root + "|/home /dev/sda2 keep start=2048", "takes no additional options"),
            (root + "|swap /dev/sda3 format start=2048", "takes no additional options"),
            (root + "|/home /dev/sda2 keep extra more", "expected <mount point>"),
            (root + "|/boot /dev/sda4 keep", "reusing an EFI system partition is not available"),
            (root + "|/boot /dev/sda4 format", "reusing an EFI system partition is not available"),
        ]
        for text, message in cases:
            with self.subTest(plan=text):
                self.invalid(message, plan(text))
        out = self.valid(plan(root + "|/home /dev/sda2 keep|swap /dev/sda3 keep"))
        for line in out.split("Disk commands, in order:")[1].splitlines():
            if line.strip().startswith(("wipefs", "mkfs", "mkswap")):
                self.assertNotIn(line.split()[-1], ["/dev/sda2", "/dev/sda3", "/dev/sda4"], line)
        efi = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
        self.dev("/dev/sda4")["parttype"] = efi
        self.table()["partitions"][3]["type"] = efi.upper()
        for action in ("format", "keep"):
            with self.subTest(efi=action):
                self.invalid("refusing to use /dev/sda4 (EFI system partition)",
                             plan(root + "|/home /dev/sda4 " + action))

    def test_duplicate_filesystem_uuids(self):
        self.load("multi")
        self.dev("/dev/sdb1")["uuid"] = self.dev("/dev/sda1")["uuid"]
        self.cfg["blkid"]["/dev/sdb1"]["UUID"] = self.cfg["blkid"]["/dev/sda1"]["UUID"]
        self.invalid("duplicate filesystem UUID", "/ /dev/nvme0n1 rest\n")

    def test_full_gpt(self):
        self.load("full")
        self.invalid("no free GPT partition entry")

    def test_free_gpt_entry_reuses_gap(self):
        self.load("single")
        part = self.table()["partitions"][0]
        node = self.dev("/dev/sda1")
        part["node"] = "/dev/sda5"
        node.update(name="sda5", kname="sda5", path="/dev/sda5", partn=5)
        self.cfg["blkid"]["/dev/sda5"] = self.cfg["blkid"].pop("/dev/sda1")
        out = self.valid()
        self.assertIn("/dev/sda1: partition 1", out)
        self.assertIn("/dev/sda2: partition 2", out)

    def test_invalid_partition_tables(self):
        for change, message in [
            ("hybrid", "hybrid MBR/GPT"),
            ("backup", "backup GPT header"),
            ("primary", "primary GPT header checksum"),
        ]:
            with self.subTest(change=change):
                self.load("single")
                self.cfg["image"] = copy.deepcopy(self.cfg["sfdisk"])
                self.cfg["corrupt"] = {"/dev/sda": change}
                self.invalid(message)
        self.load("single")
        self.table()["label"] = "dos"
        self.invalid("does not have a GPT partition table")

    def test_inconsistent_kernel_partitions(self):
        self.dev("/dev/sda1")["start"] += 2048
        self.invalid("lsblk and GPT disagree")

    def test_nonempty_unrecognized_disk(self):
        self.load("blank")
        self.cfg["corrupt"] = {"/dev/sda": "data"}
        self.invalid("is not completely empty")

    def test_unrecognized_disk_with_backup_gpt_signature_or_child(self):
        for change in ("backup", "signature", "child"):
            with self.subTest(change=change):
                self.load("blank")
                if change == "backup":
                    table = copy.deepcopy(FIXTURES["single"]["sfdisk"]["/dev/sda"]["partitiontable"])
                    table["partitions"] = []
                    self.cfg["backup_tests"] = {"/dev/sda": table}
                    message = "is not completely empty and has no valid GPT partition table"
                elif change == "signature":
                    self.cfg["blkid"]["/dev/sda"] = {"PTTYPE": "gpt", "PTUUID": str(uuid.UUID(int=55))}
                    message = "has existing contents but no readable GPT partition table"
                else:
                    child = copy.deepcopy(FIXTURES["single"]["lsblk"]["blockdevices"][0]["children"][0])
                    self.dev("/dev/sda")["children"] = [child]
                    message = "has existing devices but no readable GPT partition table"
                self.invalid(message)

    def test_probe_errors_fail_closed(self):
        self.cfg["blkid_errors"] = {"/dev/sda": "blkid: error: /dev/sda: Permission denied"}
        self.invalid("Permission denied")
        self.load("blank")
        self.cfg["sfdisk_error"] = "sfdisk: /dev/sda: Permission denied"
        self.invalid("cannot read the partition table")
        self.load("single")
        self.cfg["lsblk_raw"] = '{"blockdevices": ['
        self.invalid("could not parse lsblk output")

    def test_residual_signature(self):
        self.cfg["blkid"]["/dev/sda@2147483648"] = {"TYPE": "ext4"}
        self.invalid("contains an existing signature")

    def test_explicit_start_alignment_and_overlap(self):
        out = self.valid("/ /dev/sda 21GiB start=8388608\n")
        self.assertIn("sectors 8388608-52428799", out)
        self.assertIn("/dev/sda2: partition 2, sectors 52428800-54525951", out)
        self.invalid("not aligned to 1 MiB", "/ /dev/sda 21GiB start=8388609\n")
        self.invalid("overlaps a partition", "/ /dev/sda 21GiB start=2048\n")
        self.invalid("does not fit in one unallocated region", "/ /dev/sda 21GiB start=125829120\n")
        self.invalid("overlaps a partition", "/ /dev/sda 21GiB start=8388608\n/boot /dev/sda 1GiB start=8388608\n")

    def test_minimum_sizes(self):
        self.invalid("root (/) must be at least", "/ /dev/sda 19000MiB\n")
        self.invalid("/home must be at least", "/ /dev/sda 21GiB\n/home /dev/sda 512MiB\n")
        self.invalid("swap must be at least", "/ /dev/sda 21GiB\nswap /dev/sda 512MiB\n")
        self.invalid("new EFI system partition must be 1GiB", "/ /dev/sda rest\n/boot /dev/sda 512MiB\n")

    def test_plan_is_data(self):
        marker = self.base / "executed"
        for plan in [
            "/ /dev/sda $(touch " + str(marker) + ")\n",
            "/ /dev/sda rest\n/var /dev/sda 2GiB\n",
            "/boot /dev/sda 1GiB\n",
            "/ /dev/sda rest\n/home /dev/sda rest\n",
        ]:
            with self.subTest(plan=plan):
                result = self.run_plan(plan)
                self.assertNotEqual(result.returncode, 0)
        self.assertFalse(marker.exists())
        self.valid("# my disk plan\n\n/ /dev/sda 21GiB")

    def test_disk_alias(self):
        alias = self.root / "dev/disk/by-id/system"
        alias.parent.mkdir(parents=True, exist_ok=True)
        self.build()
        alias.symlink_to("../../sda")
        self.valid("/ /dev/disk/by-id/system rest\n")

    def test_requires_64_bit_uefi(self):
        self.cfg["bios"] = True
        self.invalid("requires 64-bit UEFI")
        self.load("single")
        self.cfg["efi_bits"] = "32"
        self.invalid("requires 64-bit UEFI")

    def test_four_kib_sectors(self):
        self.load("blank4k")
        out = self.valid()
        self.assertIn("/dev/sda1: partition 1, sectors 256-262399 (4096-byte sectors)", out)

    def test_target_mount_in_use(self):
        self.cfg["mounts"] = ["30 20 0:5 / /mnt rw - tmpfs tmpfs rw"]
        self.invalid("/mnt is already mounted")

    def test_yes_does_not_write(self):
        plan = self.base / "plan with spaces"
        self.valid(args=["--advanced", "--yes", "--dry-run", "--plan=" + str(plan)],
                   env_extra={"DEMIARCH_YES": "yes", "WIZ_CONFIRMED": "1",
                              "DEMIARCH_DISKS": "/dev/sda"})

    def test_write_mode_requires_confirmation(self):
        plan = str(self.base / "plan with spaces")
        hook = {"DEMIARCH_ADVANCED_TEST": "demiarch-advanced-loop-or-mock-test",
                "DEMIARCH_USER": "alex", "DEMIARCH_PASSWORD": "test-password",
                "DEMIARCH_PROFILE": "minimal"}
        result = self.run_plan(args=["--advanced", "--plan", plan], env_extra=hook)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines()[0], "Advanced disk plan")
        self.assertIn("the warnings were not acknowledged", result.stderr)
        self.assertIn("Nothing on your drives was changed.", result.stderr)

        for bypass_args, env in [
            (["--advanced", "--plan", plan], dict(hook, DEMIARCH_YES="yes")),
            (["--yes", "--advanced", "--plan", plan], hook),
        ]:
            with self.subTest(args=bypass_args):
                result = self.run_plan(args=bypass_args, env_extra=env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Advanced mode never skips its typed confirmation", result.stderr)

        result = self.run_plan(args=["--advanced"], env_extra=hook)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("error: input ended", result.stderr)

        result = self.run_plan(args=["--dry-run", "--plan", plan],
                               env_extra={"DEMIARCH_YES": "yes"})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.commands, [])


DEDICATED_ESP_SHA256 = ['cac1d1f4dd4a7b5143d2ac922519bdfb0770e9dc2dee85173d8db6b208313a55', 'cac1d1f4dd4a7b5143d2ac922519bdfb0770e9dc2dee85173d8db6b208313a55']


class SharedEspTests(unittest.TestCase):
    """Shared ESP planning uses temporary FAT images and stubbed disk commands."""

    load = AdvancedDiskTests.load
    dev = AdvancedDiskTests.dev
    table = AdvancedDiskTests.table
    put = AdvancedDiskTests.put
    write_gpt = AdvancedDiskTests.write_gpt
    run_plan = AdvancedDiskTests.run_plan
    valid = AdvancedDiskTests.valid
    invalid = AdvancedDiskTests.invalid
    PLAN = "/ /dev/sda rest\n/boot /dev/sda1 share\n"
    ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"

    def setUp(self):
        AdvancedDiskTests.setUp(self)
        self.load("dual")
        self.image = self.base / "esp.img"
        path = self.system_path()
        self.mkfs = shutil.which("mkfs.fat", path=path)
        self.blkid = shutil.which("blkid", path=path)
        self.mdir = shutil.which("mdir", path=path)
        for tool in (self.mkfs, self.blkid, self.mdir, shutil.which("mmd"), shutil.which("mcopy")):
            self.assertIsNotNone(tool, "shared ESP tests require dosfstools, mtools and util-linux")
        self.make_image()

    def system_path(self):
        return "/usr/sbin:/usr/bin:/sbin:/bin"

    def tool(self, *args):
        return subprocess.run([str(a) for a in args], check=True, text=True,
                              capture_output=True, env=dict(os.environ, LC_ALL="C", MTOOLS_SKIP_CHECK="1")).stdout

    def make_image(self, fat=32, mib=640, efi=True, extra=None):
        if self.image.exists():
            self.image.unlink()
        self.tool(self.mkfs, "-F", str(fat), "-C", self.image, str(mib * 1024))
        if efi:
            self.tool("mmd", "-i", self.image, "::/EFI")
            self.tool("mmd", "-i", self.image, "::/EFI/Microsoft")
            source = self.base / "boot.efi"
            source.write_bytes(b"existing boot file")
            self.tool("mcopy", "-i", self.image, source, "::/EFI/Microsoft/bootmgfw.efi")
        if extra:
            if extra.endswith("/"):
                self.tool("mmd", "-i", self.image, "::/EFI/" + extra.rstrip("/"))
            else:
                source = self.base / "extra"
                source.write_bytes(b"existing")
                self.tool("mcopy", "-i", self.image, source, "::/EFI/" + extra)
        info = {}
        for line in self.tool(self.blkid, "-p", "-o", "export", self.image).splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k] = v
        node = self.dev("/dev/sda1")
        node["uuid"] = info["UUID"]
        node["fstype"] = "vfat"
        self.cfg["blkid"]["/dev/sda1"] = {
            "TYPE": info["TYPE"], "UUID": info["UUID"], "VERSION": info["VERSION"],
            "PARTTYPE": self.ESP,
        }
        self.cfg["shared"] = {"type": self.ESP}

    def build(self):
        target = self.root / "dev/sda1"
        # Detach the previous link before the base fixture rewrites its files.
        if target.exists():
            target.unlink()
        AdvancedDiskTests.build(self)
        target.unlink()
        os.link(self.image, target)

    def direct(self, **changes):
        cfg = json.loads(json.dumps(self.cfg))
        cfg["shared"].update(changes)
        cfg["shared"]["direct"] = str(self.image)
        (self.base / "machine.json").write_text(json.dumps(cfg))
        (self.base / "commands").write_text("")
        env = dict(os.environ, PATH=str(self.bin) + ":" + self.system_path(),
                   ADV_TEST_DIR=str(self.base))
        result = subprocess.run(
            ["bash", "-c", 'set -euo pipefail; source "$1"; ad_check_shared_esp "$2"',
             "bash", str(REPO / "core/lib/advanced-disks.sh"), str(self.image)],
            env=env, text=True, capture_output=True, stdin=subprocess.DEVNULL)
        commands = [json.loads(line) for line in (self.base / "commands").read_text().splitlines()]
        self.assertTrue(all(c[0] in ("lsblk", "blkid", "mdir") for c in commands), commands)
        return result.returncode, result.stdout.strip(), result.stderr

    def assert_refused(self, reason, **changes):
        rc, out, err = self.direct(**changes)
        self.assertNotEqual(rc, 0, err)
        self.assertEqual(out, reason, err)

    def digest(self):
        h = hashlib.sha256()
        with open(self.image, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def test_shared_esp_passes_and_preserves_image(self):
        before = self.digest()
        self.assertEqual(self.direct()[:2], (0, ""))
        out = self.valid(self.PLAN)
        self.assertIn("shared ESP: /dev/sda1", out)
        for passed in [
            "passed: GPT partition type is EFI system partition",
            "passed: filesystem is FAT32",
            "passed: at least 512 MiB free",
            "passed: EFI/demiarch does not exist",
        ]:
            self.assertIn(passed, out)
        self.assertIn("/dev/sda1: shared ESP (not formatted) -> /boot", out)
        self.assertNotIn("This plan cannot be installed by the current version", out)
        self.assertIn("(after pacstrap; files only in EFI/demiarch)", out)
        commands = out.split("Disk commands, in order:")[1]
        self.assertNotIn("mkfs.fat", commands)
        for line in commands.splitlines():
            if line.strip().startswith(("mkfs", "printf", "wipefs")):
                self.assertNotIn("/dev/sda1", line)
        self.assertIn(["lsblk", "-no", "PARTTYPE", "/dev/sda1"], self.commands)
        self.assertEqual(self.digest(), before)

    def test_shared_esp_without_efi_directory(self):
        self.make_image(efi=False)
        self.assertEqual(self.direct()[:2], (0, ""))

    def test_shared_esp_failure_reasons(self):
        self.assert_refused("not-esp", type="0fc63daf-8483-4772-8e79-3d69d8477de4")
        self.cfg["shared"]["type"] = "0fc63daf-8483-4772-8e79-3d69d8477de4"
        self.invalid("cannot share /dev/sda1: not-esp", self.PLAN)
        self.cfg["shared"]["type"] = self.ESP

        self.make_image(fat=16, mib=64)
        self.assert_refused("not-fat32")
        self.invalid("cannot share /dev/sda1: not-fat32", self.PLAN)

        self.make_image(mib=512)
        self.assert_refused("insufficient-space")
        self.invalid("cannot share /dev/sda1: insufficient-space", self.PLAN)

        for name in ("demiarch/", "DEMIARCH/", "DemiArch/", "DeMiArCh"):
            with self.subTest(name=name):
                self.make_image(extra=name)
                self.assert_refused("demiarch-exists")
                self.invalid("cannot share /dev/sda1: demiarch-exists", self.PLAN)

    def test_shared_esp_hidden_directory(self):
        mattrib = shutil.which("mattrib", path=self.system_path())
        if not mattrib:
            self.skipTest("mattrib is not installed")
        self.make_image(extra="DemiArch/")
        self.tool(mattrib, "-i", self.image, "+h", "::/EFI/DemiArch")
        self.assert_refused("demiarch-exists")

    def test_shared_esp_tool_failures_refuse(self):
        cases = [
            ("lsblk", "partition-type-check-failed"),
            ("blkid", "filesystem-check-failed"),
            ("root", "free-space-check-failed"),
            ("malformed", "free-space-check-failed"),
            ("efi", "efi-directory-check-failed"),
        ]
        for failure, reason in cases:
            with self.subTest(failure=failure):
                self.assert_refused(reason, fail=failure)
                self.cfg["shared"]["fail"] = failure
                self.invalid("cannot share /dev/sda1: " + reason, self.PLAN)
                del self.cfg["shared"]["fail"]

    def test_shared_esp_executor_rechecks_before_writing(self):
        # Changing the ESP after planning must stop both execution entry points.
        before = self.digest()
        self.tool("mmd", "-i", self.image, "::/EFI/DEMIARCH")
        changed = self.digest()
        hook = {"DEMIARCH_ADVANCED_TEST": "demiarch-advanced-loop-or-mock-test",
                "DEMIARCH_USER": "alex", "DEMIARCH_PASSWORD": "test-password",
                "DEMIARCH_PROFILE": "minimal"}
        plan = str(self.base / "plan with spaces")
        self.invalid("cannot share /dev/sda1: demiarch-exists", self.PLAN,
                     args=["--advanced", "--plan", plan], env_extra=hook)
        self.assertNotEqual(before, changed)
        self.assertEqual(self.digest(), changed)
        script = ('set -euo pipefail; declare -gA AD_REQ=() AD_PLAN=(); '
                  'source "$1"; source "$2"; '
                  'ad_check_shared_esp() { AD_SHARED_REASON=demiarch-exists; return 1; }; '
                  'AD_REQ["/boot.action"]=share; AD_PLAN["/boot.action"]=share; '
                  'AD_PLAN["/boot.part"]=/dev/sda1; adv_execute "$3"')
        result = subprocess.run(
            ["bash", "-c", script, "bash", str(REPO / "core/lib/advanced-disks.sh"),
             str(REPO / "core/lib/advanced-disks-exec.sh"), str(REPO)],
            env=dict(os.environ, PATH=str(self.bin) + ":" + self.system_path(), ADV_TEST_DIR=str(self.base)),
            text=True, capture_output=True, stdin=subprocess.DEVNULL)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot share /dev/sda1: demiarch-exists", result.stderr)

    def test_shared_esp_with_blank_disk_is_accepted(self):
        blank = copy.deepcopy(FIXTURES["blank"]["lsblk"]["blockdevices"][0])
        existing = [d["path"] for d in self.cfg["lsblk"]["blockdevices"]]
        name = next(n for n in ("sdc", "sdd", "sde") if "/dev/" + n not in existing)
        dev = "/dev/" + name
        blank.update(name=name, path=dev, kname=name, serial="blank-disk")
        blank["maj:min"] = "8:240"
        self.cfg["lsblk"]["blockdevices"].append(blank)
        plan = f"/ /dev/sda rest\n/boot /dev/sda1 share\n/home {dev} rest\n"
        out = self.valid(plan)
        self.assertIn(f"new GPT partition table on {dev}", out)
        self.assertIn("/dev/sda1: shared ESP (not formatted) -> /boot", out)
        self.assertNotIn("not supported yet", out)
        before = self.digest()
        hook = {"DEMIARCH_ADVANCED_TEST": "demiarch-advanced-loop-or-mock-test",
                "DEMIARCH_USER": "alex", "DEMIARCH_PASSWORD": "test-password",
                "DEMIARCH_PROFILE": "minimal"}
        # The saved plan is accepted too; it stops only at the typed confirmation.
        result = self.run_plan(plan, args=["--advanced", "--plan", str(self.base / "plan with spaces")],
                               env_extra=hook)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("the warnings were not acknowledged", result.stderr)
        self.assertNotIn("not supported yet", result.stderr)
        self.assertEqual(self.digest(), before)

    def test_share_is_only_for_boot(self):
        for mount in ("/", "/home", "swap"):
            with self.subTest(mount=mount):
                self.invalid("share is only available for /boot",
                             mount + " /dev/sda1 share\n")
        self.invalid("takes no additional options",
                     "/ /dev/sda rest\n/boot /dev/sda1 share start=2048\n")
        self.invalid("refusing to use /dev/sda1 (EFI system partition)",
                     "/ /dev/sda rest\n/home /dev/sda1 keep\n")

    def test_dedicated_esp_output_unchanged(self):
        for index, plan in enumerate(("/ /dev/sda rest\n", "/ /dev/sda rest\n/boot /dev/sda 1GiB\n")):
            with self.subTest(plan=plan):
                out = self.valid(plan)
                self.assertNotIn("shared ESP", out)
                self.assertFalse(any(c[:3] == ["lsblk", "-no", "PARTTYPE"] for c in self.commands))
                self.assertIn("mkfs.fat -F 32", out)
                self.assertEqual(hashlib.sha256(out.encode()).hexdigest(), DEDICATED_ESP_SHA256[index], out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
