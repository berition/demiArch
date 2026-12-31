#!/usr/bin/env python3
# Advanced disk executor tests. Every disk is a temporary file and every disk
# command is a test double; no real device is accessed.
import copy
import importlib.util
import json
import re
import os
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("advanced_disks", TESTS / "test-advanced-disks-562.py")
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def change_existing(cfg, change):
    _, dev, field = change
    node = next(n for n in planner.walk(cfg["lsblk"]["blockdevices"]) if n["path"] == dev)
    value = "ChangedLabel" if field == "label" else str(uuid.UUID(int=0xffff))
    node[field] = value
    cfg["blkid"][dev]["LABEL" if field == "label" else "UUID"] = value
    cfg.pop("existing_change")


def change_blank(cfg, root, change):
    disk = next(n for n in planner.walk(cfg["lsblk"]["blockdevices"]) if n["path"] == "/dev/sda")
    if change == "backup":
        image = copy.deepcopy(planner.FIXTURES["single"]["sfdisk"]["/dev/sda"])
        image["partitiontable"].update(device="/dev/sda", sectorsize=disk["log-sec"], partitions=[])
        if root is None:
            cfg.setdefault("backup_tests", {})["/dev/sda"] = image["partitiontable"]
        else:
            h = planner.AdvancedDiskTests()
            h.cfg = cfg
            write_backup_only(h, root / "dev/sda", disk, image["partitiontable"])
    elif change == "signature":
        cfg["blkid"]["/dev/sda"] = {"PTTYPE": "gpt", "PTUUID": str(uuid.UUID(int=55))}
    elif change == "filesystem":
        cfg["blkid"]["/dev/sda"] = {"TYPE": "ext4", "UUID": str(uuid.UUID(int=56))}
    elif change == "child":
        child = copy.deepcopy(planner.FIXTURES["single"]["lsblk"]["blockdevices"][0]["children"][0])
        child.update(mountpoints=[])
        disk["children"] = [child]
        if root is not None:
            (root / child["path"].lstrip("/")).touch()
            (root / "sys/class/block" / child["kname"] / "holders").mkdir(parents=True, exist_ok=True)
    else:
        raise AssertionError(change)


def write_backup_only(h, path, disk, table):
    with open(path, "r+b") as f:
        h.write_gpt(f, disk, table)
        f.seek(0)
        f.write(bytes(1024 * 1024))


def mock_main():
    name = Path(sys.argv[0]).name
    args = sys.argv[1:]
    base = Path(os.environ["ADV_TEST_DIR"])
    root = Path(os.environ["DEMIARCH_SYSROOT"])
    state = base / "machine.json"
    cfg = json.loads(state.read_text())
    helper = planner.AdvancedDiskTests()
    helper.cfg = cfg

    def save():
        state.write_text(json.dumps(cfg))

    def record(extra=None):
        with open(base / "commands", "a") as log:
            log.write(json.dumps([name] + args + ([extra] if extra is not None else [])) + "\n")

    def find(path):
        return next(n for n in planner.walk(cfg["lsblk"]["blockdevices"]) if n["path"] == path)

    change = cfg.get("existing_change")
    if name == "lsblk" and change and change[0] == "before" and cfg.get("lsblk_calls", 0) == 1:
        change_existing(cfg, change)

    if name == "lsblk":
        cfg["lsblk_calls"] = cfg.get("lsblk_calls", 0) + 1
        if cfg["lsblk_calls"] == 2 and cfg.get("mutate"):
            change = cfg["mutate"]
            disk = find("/dev/sda")
            table = cfg["sfdisk"]["/dev/sda"]["partitiontable"]
            new_id = "00000000-0000-0000-0000-000000000099"
            mounts = root / "proc/self/mountinfo"
            if change == "mount":
                with open(mounts, "a") as f:
                    f.write("30 20 8:1 / /media/data rw - ext4 /dev/sda1 rw\n")
            elif change == "mnt":
                with open(mounts, "a") as f:
                    f.write("30 20 0:5 / /mnt rw - tmpfs tmpfs rw\n")
            elif change == "other-disk-mount":
                find("/dev/sdb1")["mountpoints"] = ["/media/other"]
            else:
                if change == "size":
                    disk["size"] += 1024 * 1024
                    table["lastlba"] += 1024 * 1024 // disk["log-sec"]
                elif change == "table":
                    table["partitions"][0]["uuid"] = new_id
                    find(table["partitions"][0]["node"])["partuuid"] = new_id
                elif change == "gpt-id":
                    table["id"] = new_id
                    disk["ptuuid"] = new_id
                    cfg["blkid"]["/dev/sda"]["PTUUID"] = new_id
                with open(root / "dev/sda", "r+b") as f:
                    f.truncate(disk["size"])
                    helper.write_gpt(f, disk, table)
        save()

    if (name in ("lsblk", "blkid", "mdir")
            or (name == "sfdisk" and len(args) == 2 and args[0] == "--json")):
        original = base / "readonly"
        exec(compile(original.read_text(), str(original), "exec"), {"__name__": "__main__"})
        return

    if name == "sfdisk" and args[:5] == ["--append", "--wipe", "never", "--wipe-partitions", "never"] \
            and len(args) == 6:
        script = sys.stdin.read()
        record(script)
        if cfg.get("fail") == "sfdisk":
            sys.exit(1)
        diskpath = args[-1]
        disk = find(diskpath)
        table = cfg["sfdisk"][diskpath]["partitiontable"]
        for line in script.splitlines():
            number, rest = line.split(":", 1)
            number = int(number)
            fields = {}
            for field in rest.split(","):
                k, v = field.strip().split("=", 1)
                fields[k] = v.strip('"')
            partpath = diskpath + ("p" if diskpath[-1].isdigit() else "") + str(number)
            start, size = int(fields["start"]), int(fields["size"])
            entry = {"node": partpath, "start": start, "size": size, "type": fields["type"],
                     "uuid": str(uuid.UUID(int=100 + number)), "name": fields.get("name", "")}
            table.setdefault("partitions", []).append(entry)
            child = copy.deepcopy(disk)
            child.pop("children", None)
            child.update(name=Path(partpath).name, path=partpath, kname=Path(partpath).name,
                         type="part", size=size * disk["log-sec"],
                         pttype=None, ptuuid=None, parttype=fields["type"].lower(),
                         partuuid=entry["uuid"], partn=number, partlabel=fields.get("name"),
                         start=start * disk["log-sec"] // 512,
                         fstype=None, uuid=None, label=None, mountpoints=[])
            child["maj:min"] = "8:%d" % (100 + number)
            disk.setdefault("children", []).append(child)
            (root / partpath.lstrip("/")).touch()
            (root / "sys/class/block" / Path(partpath).name / "holders").mkdir(parents=True, exist_ok=True)
        with open(root / diskpath.lstrip("/"), "r+b") as f:
            helper.write_gpt(f, disk, table)
        if cfg.get("corrupt_new"):
            table["partitions"][-1]["start"] += 2048
        if cfg.get("corrupt_old"):
            table["partitions"][0]["uuid"] = str(uuid.UUID(int=999))
        if change and change[0] == "after":
            change_existing(cfg, change)
        if cfg.get("extra"):
            extra = copy.deepcopy(table["partitions"][-1])
            extra["node"] = diskpath + "9"
            table["partitions"].append(extra)
        save()
        return

    if name == "sfdisk" and len(args) == 5 \
            and args[:4] == ["--wipe", "never", "--wipe-partitions", "never"]:
        script = sys.stdin.read()
        record(script)
        if cfg.get("fail") == "sfdisk-gpt":
            sys.exit(1)
        if script != "label: gpt\n":
            sys.exit(98)
        diskpath = args[-1]
        disk = find(diskpath)
        ss = disk["log-sec"]
        ident = str(uuid.UUID(int=0x777))
        table = {"label": "gpt", "id": ident, "device": diskpath, "unit": "sectors",
                 "firstlba": 1048576 // ss, "lastlba": disk["size"] // ss - 2 - 16384 // ss,
                 "sectorsize": ss, "partitions": []}
        cfg["sfdisk"][diskpath] = {"partitiontable": table}
        disk.update(pttype="gpt", ptuuid=ident)
        cfg["blkid"][diskpath] = {"PTTYPE": "gpt", "PTUUID": ident}
        with open(root / diskpath.lstrip("/"), "r+b") as f:
            helper.write_gpt(f, disk, table)
        save()
        return

    if name == "sfdisk" and len(args) == 4 and args[0] == "--part-label":
        record()
        if cfg.get("fail") == "sfdisk-part-label":
            sys.exit(1)
        diskpath, number, label = args[1], int(args[2]), args[3]
        disk = find(diskpath)
        node = diskpath + ("p" if diskpath[-1].isdigit() else "") + str(number)
        hit = [e for e in cfg["sfdisk"][diskpath]["partitiontable"]["partitions"] if e["node"] == node]
        if not hit:
            sys.exit(1)
        hit[0]["name"] = label
        for child in disk.get("children", []):
            if child["path"] == node:
                child["partlabel"] = label
        save()
        return

    if name == "sfdisk" and len(args) == 3 and args[0] == "--delete":
        record()
        if cfg.get("fail") == "sfdisk-delete":
            sys.exit(1)
        diskpath, number = args[1], int(args[2])
        disk = find(diskpath)
        table = cfg["sfdisk"][diskpath]["partitiontable"]
        victim = [e for e in table["partitions"] if e["node"] == diskpath + ("p" if diskpath[-1].isdigit() else "") + str(number)]
        if not victim:
            sys.exit(1)
        if cfg.get("change_old_on_delete"):
            table["partitions"][0]["uuid"] = str(uuid.UUID(int=999))
        table["partitions"].remove(victim[0])
        disk["children"] = [c for c in disk.get("children", []) if c["path"] != victim[0]["node"]]
        part = root / victim[0]["node"].lstrip("/")
        if part.exists():
            part.unlink()
        with open(root / diskpath.lstrip("/"), "r+b") as f:
            f.truncate(disk["size"])
            helper.write_gpt(f, disk, table)
        save()
        return

    if name in ("blockdev", "sync"):
        record()
        return

    record()
    failure = cfg.get("fail")
    if failure == name or (failure and failure == name + ":" + (args[-1] if args else "")):
        sys.exit(1)
    # Filesystem signatures stay on the disk after a partition is deleted, and blkid finds
    # them in the unallocated space (key "disk@byte-offset"). Only wipefs removes them.
    def part_key(partpath):
        for disk in cfg["lsblk"]["blockdevices"]:
            for child in disk.get("children", []):
                if child["path"] == partpath:
                    return "%s@%d" % (disk["path"], child["start"] * 512)
        return None

    # Formatting removes the completion marker from the partition being formatted.
    if name in ("mkfs.fat", "mkfs.btrfs", "mkswap"):
        for device in planner.walk(cfg["lsblk"]["blockdevices"]):
            if device["path"] == args[-1] and device.get("partuuid"):
                marker = root / "demiarch-advanced-completed" / device["partuuid"].upper()
                if marker.exists():
                    marker.unlink()
                content = root / "demiarch-advanced-content" / device["partuuid"].upper()
                if content.exists():
                    shutil.rmtree(content)

    if name in ("wipefs", "mkfs.fat", "mkfs.btrfs", "mkswap", "swapon", "mount", "umount", "btrfs", "udevadm"):
        if name in ("mkfs.fat", "mkfs.btrfs", "mkswap"):
            fs = {"mkfs.fat": "vfat", "mkfs.btrfs": "btrfs", "mkswap": "swap"}[name]
            flag = "-n" if name == "mkfs.fat" else "-L"
            dev = args[-1]
            digest = uuid.uuid5(uuid.NAMESPACE_URL, "formatted:" + dev)
            cfg["blkid"][dev] = {"TYPE": fs, "UUID": str(digest), "LABEL": args[args.index(flag) + 1]}
            if cfg.get("signatures"):
                key = part_key(dev)
                if key:
                    cfg["blkid"][key] = {"TYPE": fs}
            save()
        if name == "wipefs" and args[:1] in (["-a"], ["--all"]):
            if cfg.get("fail_cleanup_wipe") and (base / "system-failed").exists():
                # Fail only the cleanup wipe, after the install itself has failed.
                sys.exit(1)
            key = part_key(args[-1])
            if key and key in cfg["blkid"]:
                del cfg["blkid"][key]
                save()
        return
    sys.exit(99)


def write_commands(commands):
    return [c for c in commands
            if c[0] not in ("lsblk", "blkid", "mdir", "blank-final-refresh", "blank-check-passed")
            and not (c[0] == "sfdisk" and c[1:2] == ["--json"])]


class AdvancedExecutorTests(unittest.TestCase):
    def setUp(self):
        self.d = planner.AdvancedDiskTests()
        self.d.setUp()
        self.addCleanup(self.d.doCleanups)
        d = self.d
        (d.base / "readonly").write_text(planner.MOCK)
        mock = d.base / "executor-mock"
        mock.write_text(
            "#!/usr/bin/env python3\n"
            "import importlib.util, sys\n"
            "sys.dont_write_bytecode = True\n"
            f"spec = importlib.util.spec_from_file_location('executor_tests', {str(Path(__file__).resolve())!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "module.mock_main()\n")
        mock.chmod(0o755)
        for p in d.bin.iterdir():
            name = p.name
            p.unlink()
            (d.bin / name).symlink_to(mock)

        (d.bin / "sync").symlink_to(mock)
        self.repo = d.base / "repo"
        (self.repo / "core").mkdir(parents=True)
        shutil.copy2(planner.INSTALLER, self.repo / "core/install.sh")
        shutil.copytree(planner.REPO / "core/lib", self.repo / "core/lib", symlinks=True)
        stub = r"""install_system_after_mount() {
  printf '%s\n' "$ROOT" "$ESP" "$BOOT_DISK" "$ESP_PART" "$ADVANCED_INSTALL" > "$ADV_TEST_DIR/system"
  declare -F wiz_valid_timezone >/dev/null || return 88
  [[ $- != *f* ]] || return 89
  if [ -d "$ADV_TEST_DIR/fake-root" ]; then
    mkinitcpio_prepare_kernels "$ADV_TEST_DIR/fake-root"
  fi
  if [ -f "$ADV_TEST_DIR/fail-system" ]; then touch "$ADV_TEST_DIR/system-failed"; return 1; fi
  ax_mark_completed
  return 0
}
"""
        (self.repo / "core/lib/install-system.sh").write_text(stub)
        self.tmp = d.base / "tmp"
        self.tmp.mkdir()
        self.use_fixture("multi")

    def use_fixture(self, name):
        self.d.load(name)
        if name == "multi":
            # Keep the target and an unrelated GPT disk.
            cfg = self.d.cfg
            cfg["lsblk"]["blockdevices"] = [
                n for n in cfg["lsblk"]["blockdevices"] if n["path"] != "/dev/nvme0n1"]
            cfg["sfdisk"].pop("/dev/nvme0n1", None)
            cfg.get("image", {}).pop("/dev/nvme0n1", None)
            for key in list(cfg["blkid"]):
                if key.startswith("/dev/nvme0n1"):
                    del cfg["blkid"][key]

    def run_exec(self, plan="/ /dev/sda 25GiB\n", answers=None, extra=None, args=None):
        d = self.d
        d.build()
        (d.base / "machine.json").write_text(json.dumps(d.cfg))
        (d.base / "commands").write_text("")
        system = d.base / "system"
        if system.exists():
            system.unlink()
        planfile = d.base / "plan"
        planfile.write_text(plan)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("DEMIARCH_") and k not in ("WIZ_CONFIRMED", "BASH_ENV")}
        env.update(
            PATH=str(d.bin) + ":/usr/sbin:/usr/bin:/sbin:/bin",
            ADV_TEST_DIR=str(d.base),
            DEMIARCH_SYSROOT=str(d.root),
            DEMIARCH_ADVANCED_TEST="demiarch-advanced-loop-or-mock-test",
            DEMIARCH_ADVANCED_LOG=str(d.base / "install.log"),
            DEMIARCH_USER="alex", DEMIARCH_PASSWORD="test-password",
            DEMIARCH_PROFILE="minimal", TMPDIR=str(self.tmp))
        for k, v in (extra or {}).items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
        if answers is None:
            answers = ["understood", "/dev/sda"]
        if args is None:
            args = ["--advanced", "--plan", str(planfile)]
        args = [str(planfile) if a == "PLAN" else a for a in args]
        r = subprocess.run(
            ["bash", str(self.repo / "core/install.sh")] + args,
            env=env, input="".join(a + "\n" for a in answers),
            text=True, capture_output=True, timeout=60, start_new_session=True)
        self.commands = [json.loads(x) for x in (d.base / "commands").read_text().splitlines()]
        self.writes = write_commands(self.commands)
        self.out = r.stdout + r.stderr
        self.assertEqual(list(self.tmp.iterdir()), [], "temporary files left behind\n" + self.out)
        return r

    def refused(self, message, **kwargs):
        r = self.run_exec(**kwargs)
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn(message, self.out)
        self.assertEqual(self.writes, [], self.out)
        self.assertFalse((self.d.base / "system").exists())
        return r

    def test_exact_command_sequence(self):
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        esp = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
        linux = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
        script = (
            f'2 : start=4196352, size=2097152, type={esp}, name="demiarch-RUNID-esp"\n'
            f'3 : start=6293504, size=52428800, type={linux}, name="demiarch-RUNID-root"\n')
        opts = "noatime,compress=zstd"
        expected = [
            ["sfdisk", "--append", "--wipe", "never", "--wipe-partitions", "never", "/dev/sda", script],
            ["udevadm", "settle"],
            ["blockdev", "--flushbufs", "/dev/sda"],
            ["wipefs", "--all", "--force", "/dev/sda2"],
            ["mkfs.fat", "-F", "32", "-n", "DEMIARCH", "/dev/sda2"],
            ["wipefs", "--all", "--force", "/dev/sda3"],
            ["mkfs.btrfs", "-f", "-L", "demiarch", "/dev/sda3"],
            ["udevadm", "settle"],
            ["mount", "/dev/sda3", "/mnt"],
        ]
        expected += [["btrfs", "subvolume", "create", "/mnt/" + s]
                     for s in ["@", "@home", "@log", "@pkg", "@snapshots"]]
        expected += [
            ["umount", "/mnt"],
            ["mount", "-o", opts + ",subvol=@", "/dev/sda3", "/mnt"],
            ["mount", "--mkdir", "-o", opts + ",subvol=@home", "/dev/sda3", "/mnt/home"],
            ["mount", "--mkdir", "-o", opts + ",subvol=@log", "/dev/sda3", "/mnt/var/log"],
            ["mount", "--mkdir", "-o", opts + ",subvol=@pkg", "/dev/sda3", "/mnt/var/cache/pacman/pkg"],
            ["mount", "--mkdir", "-o", opts + ",subvol=@snapshots", "/dev/sda3", "/mnt/.snapshots"],
            ["mount", "--mkdir", "/dev/sda2", "/mnt/boot"],
            # Completion is synced to both new filesystems before the tags are renamed.
            ["sync", "-f", "--", str(self.d.root / "demiarch-advanced-completed" / str(uuid.UUID(int=102)).upper())],
            ["sync", "-f", "--", str(self.d.root / "demiarch-advanced-completed" / str(uuid.UUID(int=103)).upper())],
            # A finished install renames its partitions to their neutral role names.
            ["sfdisk", "--part-label", "/dev/sda", "2", "demiArch ESP"],
            ["sfdisk", "--part-label", "/dev/sda", "3", "demiArch root"],
            ["blockdev", "--flushbufs", "/dev/sda"],
            ["udevadm", "settle"],
        ]
        append = next(c for c in self.writes if c[:2] == ["sfdisk", "--append"])
        runids = set(re.findall(r'name="demiarch-([0-9a-f]{8})-', append[-1]))
        self.assertEqual(len(runids), 1, append)
        expected = [c[:-1] + [c[-1].replace("RUNID", runids.pop())] if c[:2] == ["sfdisk", "--append"] else c
                    for c in expected]
        self.assertEqual(self.writes, expected)
        for c in self.commands:
            self.assertNotIn(c[0], ["swapoff", "vgchange", "mdadm", "sgdisk", "parted"])
            self.assertNotIn("label: gpt", " ".join(c))

        append = next(i for i, c in enumerate(self.commands) if c[0:2] == ["sfdisk", "--append"])
        lsblks = [i for i, c in enumerate(self.commands[:append]) if c[0] == "lsblk"]
        self.assertEqual(len(lsblks), 2)
        self.assertIn(["sfdisk", "--json", "/dev/sda"], self.commands[lsblks[1]:append])
        first_format = next(i for i, c in enumerate(self.commands) if c[0] == "wipefs")
        self.assertIn(["sfdisk", "--json", "/dev/sda"], self.commands[append + 1:first_format])

        table = json.loads((self.d.base / "machine.json").read_text())["sfdisk"]
        self.assertEqual(table["/dev/sda"]["partitiontable"]["partitions"][0],
                         self.d.table("/dev/sda")["partitions"][0])
        self.assertEqual(table["/dev/sdb"], self.d.cfg["sfdisk"]["/dev/sdb"])
        self.assertEqual((self.d.base / "system").read_text().splitlines(),
                         ["/dev/sda3", "/dev/sda2", "/dev/sda", "2", "1"])

    def test_interactive_choices_reach_executor(self):
        self.use_fixture("single")
        r = self.run_exec(args=["--advanced", "--plain"],
                          answers=["", "", "25GiB", "", "", "1", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("Continue to confirmation", self.out)
        self.assertTrue((self.d.base / "system").exists())

    def test_snapshot_changes_abort(self):
        messages = {
            "table": "the disks changed since the review",
            "gpt-id": "the disks changed since the review",
            "mount": "is mounted at /media/data",
            "other-disk-mount": "the disks changed since the review",
            "size": "the disks changed since the review",
            "mnt": "the disks changed since the review",
        }
        for change, message in messages.items():
            with self.subTest(change=change):
                self.use_fixture("multi")
                self.d.cfg["mutate"] = change
                r = self.refused(message)
                self.assertIn("Nothing on your drives was changed.", r.stderr)

    def test_typed_confirmation_mismatch(self):
        for answer in ["", "yes", "/dev/sdb", "/dev/sda ", "/dev/SDA"]:
            with self.subTest(answer=answer):
                self.refused("so nothing was done", answers=["understood", answer])
        self.refused("the warnings were not acknowledged", answers=["yes", "/dev/sda"])
        self.refused("so nothing was done", answers=["understood"])

    def test_confirmation_bypasses_are_refused(self):
        cases = [
            (["--advanced", "--yes", "--plan", "PLAN"], {}),
            (["--advanced", "-y", "--plan", "PLAN"], {}),
            (["--advanced", "--plan", "PLAN"], {"DEMIARCH_YES": "yes"}),
            (["--advanced", "--plan", "PLAN"], {"WIZ_CONFIRMED": "1"}),
        ]
        for args, extra in cases:
            with self.subTest(args=args, extra=extra):
                self.refused("Advanced mode never skips its typed confirmation", args=args, extra=extra)

    def test_busy_installation_mount_is_refused(self):
        for mount in ["/mnt", "/mnt/boot"]:
            with self.subTest(mount=mount):
                self.d.cfg["mounts"] = [f"30 20 0:5 / {mount} rw - tmpfs tmpfs rw"]
                self.refused(f"{mount} is already mounted")

    def test_test_hook_requires_exact_marker(self):
        for marker in [None, "", "1", "yes", "demiarch-advanced-loop-or-mock-test "]:
            with self.subTest(marker=marker):
                r = self.run_exec(extra={"DEMIARCH_ADVANCED_TEST": marker})
                self.assertNotEqual(r.returncode, 0, self.out)
                self.assertEqual(self.writes, [], self.out)
        # A mock sysroot cannot fall back to a real system disk command.
        real = shutil.which("wipefs", path="/usr/sbin:/usr/bin:/sbin:/bin")
        if real:
            target = self.d.bin / "wipefs"
            target.unlink()
            target.symlink_to(real)
            self.refused("requires a test double for wipefs")

    def test_environment_dry_run_never_writes(self):
        r = self.run_exec(extra={"DEMIARCH_DRY_RUN": "1"})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("Dry run: nothing was changed.", r.stdout)
        self.assertEqual(self.writes, [])

    def blank_trace(self):
        script = self.d.base / "blank-change.py"
        script.write_text(
            "import importlib.util, json, os, sys\n"
            "from pathlib import Path\n"

            f"spec2 = importlib.util.spec_from_file_location('ex', {str(Path(__file__).resolve())!r})\n"
            "e = importlib.util.module_from_spec(spec2)\n"
            "spec2.loader.exec_module(e)\n"
            "state = Path(os.environ['ADV_TEST_DIR']) / 'machine.json'\n"
            "cfg = json.loads(state.read_text())\n"
            "root = Path(os.environ['DEMIARCH_SYSROOT'])\n"
            "e.change_blank(cfg, root, sys.argv[1])\n"
            "state.write_text(json.dumps(cfg))\n")
        with (self.repo / "core/lib/advanced-disks-exec.sh").open("a") as f:
            f.write(r"""
eval "$(declare -f ax_init_blank | sed '1s/^ax_init_blank /test_original_ax_init_blank /')"
eval "$(declare -f adv_check_blank | sed '1s/^adv_check_blank /test_original_adv_check_blank /')"
ax_init_blank() {
  printf '["blank-final-refresh","%s"]\n' "$1" >> "$ADV_TEST_DIR/commands"
  if [[ -r $ADV_TEST_DIR/blank-change ]]; then
    python3 "$ADV_TEST_DIR/blank-change.py" "$(cat "$ADV_TEST_DIR/blank-change")"
  fi
  test_original_ax_init_blank "$@"
}
adv_check_blank() {
  test_original_adv_check_blank "$@"
  printf '["blank-check-passed","%s"]\n' "$1" >> "$ADV_TEST_DIR/commands"
}
""")

    def test_blank_disk_plans_and_creates_gpt_before_partitions(self):
        self.use_fixture("blank")
        plan = "/ /dev/sda rest\n"
        r = self.run_exec(plan=plan, args=["--advanced", "--dry-run", "--plan", "PLAN"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("new GPT partition table on /dev/sda", r.stdout)
        self.assertIn("printf 'label: gpt\\n1 : start=2048", r.stdout)
        self.assertNotIn("This plan cannot be installed by the current version:", r.stdout)
        self.assertEqual(self.writes, [])

        self.blank_trace()
        r = self.run_exec(plan=plan, answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("A new GPT partition table will be created on /dev/sda.", self.out)
        self.assertEqual(self.writes, [], self.out)

        self.use_fixture("blank")
        r = self.run_exec(plan=plan, answers=["/dev/sda"],
                          extra={"DEMIARCH_ADVANCED_STOP_AFTER": "mount"})
        self.assertEqual(r.returncode, 0, self.out)
        label = ["sfdisk", "--wipe", "never", "--wipe-partitions", "never", "/dev/sda", "label: gpt\n"]
        self.assertEqual(self.writes[0], label, self.out)
        self.assertEqual(self.writes[1], ["udevadm", "settle"], self.out)
        self.assertEqual(self.writes[2][:6],
                         ["sfdisk", "--append", "--wipe", "never", "--wipe-partitions", "never"])
        index = self.commands.index(label)
        self.assertEqual(self.commands[index - 1], ["blank-check-passed", "/dev/sda"], self.commands)
        refresh = self.commands.index(["blank-final-refresh", "/dev/sda"])
        self.assertLess(refresh, index - 1)
        self.assertEqual(self.commands[refresh + 1][0], "lsblk")
        state = json.loads((self.d.base / "machine.json").read_text())
        table = state["sfdisk"]["/dev/sda"]["partitiontable"]
        self.assertEqual(table["label"], "gpt")
        self.assertEqual([p["node"] for p in table["partitions"]], ["/dev/sda1", "/dev/sda2"])
        run_state = (self.d.root / "run/demiarch-advanced/created").read_text()
        self.assertIn(table["id"].upper(), run_state.upper())
        self.assertIn(["mount", "/dev/sda2", "/mnt"], self.writes)

    def test_blank_disk_with_backup_gpt_signatures_or_children_is_refused(self):
        messages = {
            "backup": "is not completely empty and has no valid GPT partition table",
            "signature": "has existing contents but no readable GPT partition table",
            "filesystem": "contains ext4 directly on the whole disk",
            "child": "has existing devices but no readable GPT partition table",
        }
        for change, message in messages.items():
            with self.subTest(change=change, when="planning"):
                self.use_fixture("blank")
                change_blank(self.d.cfg, None, change)
                self.refused(message, plan="/ /dev/sda rest\n", answers=["/dev/sda"])

        self.blank_trace()
        for change, message in messages.items():
            with self.subTest(change=change, when="execution"):
                self.use_fixture("blank")
                (self.d.base / "blank-change").write_text(change)
                self.refused(message, plan="/ /dev/sda rest\n", answers=["/dev/sda"])
                self.assertIn(["blank-final-refresh", "/dev/sda"], self.commands)

    def test_blank_disk_gpt_creation_failure_stops(self):
        self.use_fixture("blank")
        self.d.cfg["fail"] = "sfdisk-gpt"
        r = self.run_exec(plan="/ /dev/sda rest\n", answers=["/dev/sda"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("could not create a GPT partition table on /dev/sda", self.out)
        self.assertEqual([c[0] for c in self.writes], ["sfdisk"], self.out)

    def test_new_home_and_swap_in_free_space(self):
        plan = "/ /dev/sda 25GiB\n/home /dev/sda 2GiB\nswap /dev/sda 2GiB\n"
        r = self.run_exec(plan=plan)
        self.assertEqual(r.returncode, 0, self.out)
        home_mount = ["mount", "--mkdir", "-t", "btrfs", "-o", "defaults", "/dev/sda4", "/mnt/home"]
        for command in [
            ["mkfs.btrfs", "-f", "-L", "demiarch-home", "/dev/sda4"],
            ["mkswap", "-L", "demiarch-swap", "/dev/sda5"],
            home_mount,
        ]:
            self.assertIn(command, self.writes)
        self.assertNotIn(["btrfs", "subvolume", "create", "/mnt/@home"], self.writes)
        self.use_fixture("single")
        r = self.run_exec(args=["--advanced", "--plain"],
                          answers=["", "", "25GiB", "2GiB", "", "1", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("Continue to confirmation", self.out)
        self.assertIn(home_mount, self.writes)

    def test_post_append_mismatch_prevents_formatting(self):
        for key in ("corrupt_new", "corrupt_old", "extra"):
            with self.subTest(key=key):
                self.use_fixture("multi")
                self.d.cfg[key] = True
                r = self.run_exec()
                self.assertNotEqual(r.returncode, 0, self.out)
                # The earliest detected mismatch is a safe stop; don't require a later check.
                self.assertRegex(
                    r.stderr,
                    r"error: .*(sfdisk and GPT disagree|is not at its planned sectors|"
                    r"existing partition .* changed|unexpected partition)",
                    self.out)
                self.assertIn("The Advanced install stopped.", r.stderr)
                self.assertFalse([c for c in self.commands if c[0].startswith("mkfs")],
                                 "expected the executor to stop before any mkfs\n" + self.out)
                self.assertFalse(any(c[0] in ("mkfs.fat", "mkfs.btrfs", "mount")
                                     for c in self.commands), self.out)
                # Cleanup may clear signatures on the partitions it removes, never format them.
                self.assertFalse(any(c[0] == "wipefs" and c[1:2] != ["-a"]
                                     for c in self.commands), self.out)

    def test_failures_stop_and_unmount_only_own_mounts(self):
        cases = [
            ("sfdisk", "could not add the planned partitions", []),
            ("mkfs.btrfs", "could not format /dev/sda3 as Btrfs", []),
            ("btrfs", "could not create subvolume @", ["/mnt"]),
            ("mount:/mnt/var/log", "could not mount /mnt/var/log", ["/mnt/home", "/mnt"]),
            ("mount:/mnt/boot", "could not mount /dev/sda2 at /mnt/boot",
             ["/mnt/.snapshots", "/mnt/var/cache/pacman/pkg", "/mnt/var/log", "/mnt/home", "/mnt"]),
            ("system", None,
             ["/mnt/boot", "/mnt/.snapshots", "/mnt/var/cache/pacman/pkg", "/mnt/var/log",
              "/mnt/home", "/mnt"]),
        ]
        for failure, message, unmounts in cases:
            with self.subTest(failure=failure):
                self.use_fixture("multi")
                if failure == "system":
                    (self.d.base / "fail-system").touch()
                else:
                    self.d.cfg["fail"] = failure
                self.d.cfg["mounts"] = ["30 20 0:5 / /media/other rw - tmpfs tmpfs rw"]
                r = self.run_exec()
                self.assertNotEqual(r.returncode, 0, self.out)
                writes = self.writes
                if message:
                    self.assertIn(message, r.stderr)
                    self.assertIn("The Advanced install stopped.", r.stderr)
                    name, _, suffix = failure.partition(":")
                    index = next(i for i, c in enumerate(writes)
                                 if c[0] == name and (not suffix or c[-1] == suffix)) + 1
                else:
                    index = writes.index(["mount", "--mkdir", "/dev/sda2", "/mnt/boot"]) + 1
                expected = [["umount", "--", m] for m in unmounts]
                if failure != "sfdisk":
                    expected += [
                        ["wipefs", "-a", "--", "/dev/sda2"],
                        ["sfdisk", "--delete", "/dev/sda", "2"],
                        ["udevadm", "settle"],
                        ["wipefs", "-a", "--", "/dev/sda3"],
                        ["sfdisk", "--delete", "/dev/sda", "3"],
                        ["udevadm", "settle"],
                    ]
                self.assertEqual(writes[index:], expected, self.out)
                if failure != "system":
                    self.assertFalse((self.d.base / "system").exists())


    def test_system_install_restores_globbing(self):
        fake_root = self.d.base / "fake-root"
        mod = fake_root / "usr/lib/modules/6.18.70-1-lts"
        mod.mkdir(parents=True)
        (mod / "pkgbase").write_text("linux-lts\n")
        (mod / "vmlinuz").write_bytes(b"kernel")
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        self.assertTrue((fake_root / "etc/mkinitcpio.d/linux-lts.preset").is_file(), self.out)
        self.assertTrue((fake_root / "boot/vmlinuz-linux-lts").is_file(), self.out)


    def existing_setup(self):
        self.use_fixture("multi")
        planner.existing_layout(self.d.cfg)

    def existing_run(self, *lines, **kwargs):
        erase = [line.split()[1] for line in lines if line.split()[2:3] == ["format"]]
        kwargs.setdefault("answers", ["understood", "/dev/sda"] + erase)
        return self.run_exec(plan="\n".join(lines) + "\n", **kwargs)

    def test_existing_partition_refusals_write_nothing(self):
        root = "/ /dev/sda1 format"
        cases = [
            (["/ /dev/sda3 format"], None, "root (/) on /dev/sda3 is 2147483648 bytes"),
            ([root, "/home /dev/sda4 keep"], None, "/dev/sda4 contains ntfs and is read-only here"),
            ([root, "/home /dev/sda9 keep"], None, "device not found: /dev/sda9"),
            (["/ /dev/sda format"], None, "/dev/sda is not a partition"),
            ([root, "/home /dev/sda keep"], None, "/dev/sda is not a partition"),
            ([root, "/home /dev/sda1 keep"], None, "/dev/sda1 is selected more than once"),
            ([root, "swap /dev/sda2 keep"], None, "ext4 is not an existing swap filesystem"),
            ([root, "/home /dev/sda2 keep"], True, "/dev/sda2 is mounted at /media/home"),
            ([root, "/home /dev/sda2 format"], True, "/dev/sda2 is mounted at /media/home"),
        ]
        for lines, mounted, message in cases:
            with self.subTest(lines=lines, mounted=bool(mounted)):
                self.existing_setup()
                if mounted:
                    self.d.cfg["mounts"] = ["30 20 8:52 / /media/home rw - ext4 /dev/sda2 rw"]
                erase = [line.split()[1] for line in lines if line.split()[2] == "format"]
                self.refused(message, plan="\n".join(lines) + "\n",
                             answers=["understood", "/dev/sda"] + erase)

    def test_existing_partition_confirmation(self):
        devices = ["/dev/sda1", "/dev/sda2", "/dev/sda3"]
        plan = "\n".join(["/ /dev/sda1 format", "/home /dev/sda2 format",
                             "swap /dev/sda3 format"]) + "\n"
        summaries = [
            "/dev/sda1 (25.0 GiB, ext4, label 'OldRoot') WILL BE ERASED",
            "/dev/sda2 (4.0 GiB, ext4, label 'Home') WILL BE ERASED",
            "/dev/sda3 (2.0 GiB, swap, label 'Swap') WILL BE ERASED",
        ]
        self.existing_setup()
        for index in range(3):
            for answer in ("yes", ""):
                with self.subTest(partition=devices[index], answer=answer):
                    r = self.refused(
                        "you typed '%s', not %s, so nothing was done" % (answer, devices[index]),
                        plan=plan,
                        answers=["understood", "/dev/sda"] + devices[:index] + [answer] + devices[index + 1:])
                    shown = [line for line in r.stdout.splitlines() if line.endswith("WILL BE ERASED")]
                    self.assertEqual(shown, summaries[:index + 1])
                    confirmed = [line for line in r.stdout.splitlines()
                                 if line.startswith("Erasing ") and line.endswith(" was confirmed.")]
                    self.assertEqual(confirmed,
                                     ["Erasing %s was confirmed." % dev for dev in devices[:index]])

    def test_existing_partition_changes_abort(self):
        for when in ("before", "after"):
            for dev in ("/dev/sda1", "/dev/sda2"):
                for field in ("label", "uuid"):
                    with self.subTest(when=when, dev=dev, field=field):
                        self.existing_setup()
                        self.d.cfg["existing_change"] = [when, dev, field]
                        r = self.existing_run("/ /dev/sda1 format", "/home /dev/sda2 keep")
                        self.assertNotEqual(r.returncode, 0, self.out)
                        self.assertIn("selected partition %s changed since the review" % dev, r.stderr)
                        self.assertFalse((self.d.base / "system").exists())
                        if when == "before":
                            self.assertEqual(self.writes, [], self.out)
                            self.assertIn("Nothing on your drives was changed.", r.stderr)
                        else:
                            self.assertEqual([c[0] for c in self.writes],
                                             ["sfdisk", "udevadm", "blockdev", "wipefs", "sfdisk", "udevadm"], self.out)
                            self.assertEqual(self.deletes(),
                                             [["sfdisk", "--delete", "/dev/sda", "5"]], self.out)

    def test_existing_partitions_format_keep_and_system_settings(self):
        d = self.d
        (self.repo / "core/lib/install-system.sh").write_text("""install_system_after_mount() {
  printf applied > "$ADV_TEST_DIR/system"
  python3 - "$HW_STORAGE_LAYOUT" "$DEMIARCH_KEPT_HOME" "$ADVANCED_SWAP_FSTAB" <<'PY'
import json, os, sys
base = os.environ["ADV_TEST_DIR"]
with open(base + "/state", "w") as f:
    json.dump(sys.argv[1:3], f)
if sys.argv[3]:
    with open(base + "/fstab", "a") as f:
        f.write(sys.argv[3] + chr(10))
PY
  ax_write_system_fstab "$ADV_TEST_DIR/fstab"
}
""")
        for home, swap in [("keep", "keep"), ("format", "format"), ("format", "keep")]:
            with self.subTest(home=home, swap=swap):
                self.existing_setup()
                old = copy.deepcopy(d.cfg["blkid"])
                (d.base / "fstab").write_text("\n".join([
                    "UUID=aaaa / btrfs rw,noatime,subvol=@ 0 0",
                    "UUID=aaaa /home btrfs defaults 0 0",
                    "/dev/sda3 none swap defaults 0 0",
                    "PARTUUID=" + str(uuid.UUID(int=0x203)) + " none swap defaults 0 0",
                ]) + "\n")
                r = self.existing_run("/ /dev/sda1 format", "/home /dev/sda2 " + home,
                                      "swap /dev/sda3 " + swap)
                self.assertEqual(r.returncode, 0, self.out)

                formatted = {"/dev/sda1", "/dev/sda5"}
                kept = set()
                for dev, action in (("/dev/sda2", home), ("/dev/sda3", swap)):
                    (kept if action == "keep" else formatted).add(dev)
                destructive = [c for c in self.writes
                               if c[0] in ("wipefs", "mkswap") or c[0].startswith("mkfs")]
                self.assertEqual({c[-1] for c in destructive}, formatted, self.writes)
                for c in destructive:
                    self.assertFalse(kept.intersection(c[1:]), c)

                mentioned = set(re.findall(r"/dev/[A-Za-z0-9]+",
                                           " ".join(" ".join(c) for c in self.writes)))
                self.assertFalse(mentioned & {"/dev/sda4", "/dev/sdb", "/dev/sdb1"}, self.writes)
                appended = [c for c in self.writes if c[:2] == ["sfdisk", "--append"]]
                self.assertEqual(len(appended), 1)
                self.assertEqual([line.split(":")[0].strip() for line in appended[0][-1].splitlines()],
                                 ["5"])
                renames = [c for c in self.writes if c[:2] == ["sfdisk", "--part-label"]]
                self.assertEqual(renames, [["sfdisk", "--part-label", "/dev/sda", "5", "demiArch ESP"]])

                summaries = [line.split()[0] for line in r.stdout.splitlines()
                             if line.endswith("WILL BE ERASED")]
                self.assertCountEqual(summaries, list(formatted - {"/dev/sda5"}))

                home_fs = "ext4" if home == "keep" else "btrfs"
                self.assertIn(["mount", "--mkdir", "-t", home_fs, "-o",
                               "noatime" if home == "keep" else "defaults",
                               "/dev/sda2", "/mnt/home"], self.writes)
                self.assertEqual(["mkswap", "-L", "demiarch-swap", "/dev/sda3"] in self.writes,
                                 swap == "format")
                self.assertFalse([c for c in self.writes if c[0] in ("swapon", "swapoff")])

                final = json.loads((d.base / "machine.json").read_text())
                self.assertEqual(final["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"][:4],
                                 d.table("/dev/sda")["partitions"])
                for dev in ("/dev/sda2", "/dev/sda3"):
                    same = final["blkid"][dev]["UUID"] == old[dev]["UUID"]
                    self.assertEqual(same, dev in kept, dev)
                fstab = [line for line in (d.base / "fstab").read_text().splitlines()]
                swap_uuid = final["blkid"]["/dev/sda3"]["UUID"]
                home_uuid = final["blkid"]["/dev/sda2"]["UUID"]
                self.assertEqual([line for line in fstab if line.split()[2:3] == ["swap"]],
                                 ["UUID=%s none swap defaults 0 0" % swap_uuid])
                self.assertEqual([line for line in fstab if line.split()[1:2] == ["/home"]],
                                 ["UUID=%s /home %s defaults,noatime 0 0" % (home_uuid, home_fs)])
                self.assertEqual(json.loads((d.base / "state").read_text()),
                                 ["single", "1" if home == "keep" else ""])

    # --- Failure cleanup and leftovers of a crashed run ---

    def partitions(self, disk="/dev/sda"):
        state = json.loads((self.d.base / "machine.json").read_text())
        return state["sfdisk"][disk]["partitiontable"]["partitions"]

    def reload_machine(self):
        self.d.cfg = json.loads((self.d.base / "machine.json").read_text())

    def esp_state_files(self):
        base = self.d.root / "demiarch-advanced-esp"
        return sorted(base.glob("*/.demiarch-advanced-created")) if base.exists() else []

    def deletes(self):
        return [c for c in self.commands if c[:2] == ["sfdisk", "--delete"]]

    def crash(self):
        r = self.run_exec(extra={"DEMIARCH_ADVANCED_CRASH": "1"})
        self.assertEqual(r.returncode, 137, self.out)
        self.assertEqual(self.deletes(), [])
        self.assertEqual(len(self.partitions()), 3)
        files = self.esp_state_files()
        self.assertEqual(len(files), 1, self.out)
        self.reload_machine()
        return files[0]

    def test_truthy_bypass_values_are_refused(self):
        for name in ("DEMIARCH_YES", "WIZ_CONFIRMED"):
            for value in ("1", "true", "TRUE", "yes", "YES", "Yes", "y", "Y", "on", "ON"):
                with self.subTest(name=name, value=value):
                    self.refused("Advanced mode never skips its typed confirmation",
                                 extra={name: value})
            for value in ("", "0"):
                with self.subTest(name=name, value=value):
                    r = self.run_exec(extra={name: value})
                    self.assertEqual(r.returncode, 0, self.out)

    def test_failed_install_removes_only_created_partitions(self):
        before = copy.deepcopy(self.d.table("/dev/sda")["partitions"])
        (self.d.base / "fail-system").touch()
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        created = [c for c in self.commands if c[:2] == ["sfdisk", "--append"]]
        self.assertEqual(len(created), 1)
        deletes = self.deletes()
        self.assertEqual(len(deletes), 2, self.out)
        umounts = [i for i, c in enumerate(self.commands) if c[0] == "umount"]
        first_delete = self.commands.index(deletes[0])
        self.assertTrue(umounts and max(umounts) < first_delete, self.out)
        self.assertEqual(self.partitions(), before)
        self.assertIn("Removed the partitions created by this failed run:", r.stderr)
        self.assertEqual(r.stderr.count("PARTUUID "), 2, r.stderr)
        self.assertIn("Every partition that existed before this run is unchanged.", r.stderr)
        self.assertEqual(self.esp_state_files(), [])
        # A retry finds the free space again.
        (self.d.base / "fail-system").unlink()
        self.reload_machine()
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)

    def signatures(self):
        state = json.loads((self.d.base / "machine.json").read_text())
        return {k: v for k, v in state["blkid"].items() if "@" in k}

    def cleanup_wipes(self):
        return [c for c in self.commands if c[0] == "wipefs" and c[1:2] == ["-a"]]

    def test_cleanup_wipes_created_partitions_before_deleting_them(self):
        self.d.cfg["signatures"] = True
        (self.d.base / "fail-system").touch()
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        writes = self.writes
        tail = writes[writes.index(["sfdisk", "--delete", "/dev/sda", "2"]) - 1:]
        self.assertEqual(tail, [
            ["wipefs", "-a", "--", "/dev/sda2"],
            ["sfdisk", "--delete", "/dev/sda", "2"],
            ["udevadm", "settle"],
            ["wipefs", "-a", "--", "/dev/sda3"],
            ["sfdisk", "--delete", "/dev/sda", "3"],
            ["udevadm", "settle"],
        ], self.out)
        wiped = {c[-1] for c in self.cleanup_wipes()}
        self.assertEqual(wiped, {"/dev/sda2", "/dev/sda3"})
        self.assertNotIn("/dev/sda1", wiped)
        self.assertEqual(self.signatures(), {})
        # A retry plans into the freed space and is not refused by a leftover signature.
        (self.d.base / "fail-system").unlink()
        (self.d.base / "system-failed").unlink()
        self.reload_machine()
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        self.assertNotIn("existing signature", self.out)

    def test_retry_is_refused_when_cleanup_could_not_wipe(self):
        # Without the wipe, the simulated vfat signature stays and blocks the retry.
        self.d.cfg["signatures"] = True
        self.d.cfg["fail_cleanup_wipe"] = True
        (self.d.base / "fail-system").touch()
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertEqual(len(self.deletes()), 2, self.out)
        self.assertIn("could not clear the signatures", r.stderr)
        self.assertIn("The signatures could not be cleared before removal on:", r.stderr)
        self.assertTrue(self.signatures(), "signature should remain when wipefs fails")
        (self.d.base / "fail-system").unlink()
        self.d.cfg_keep = True
        self.reload_machine()
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("existing signature (vfat)", self.out)

    def test_leftover_removal_wipes_before_deleting(self):
        self.d.cfg["signatures"] = True
        self.crash()
        r = self.run_exec(answers=["remove", "remove leftovers", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        writes = self.writes
        first = writes.index(["sfdisk", "--delete", "/dev/sda", "2"])
        self.assertEqual(writes[first - 1:first + 5], [
            ["wipefs", "-a", "--", "/dev/sda2"],
            ["sfdisk", "--delete", "/dev/sda", "2"],
            ["udevadm", "settle"],
            ["wipefs", "-a", "--", "/dev/sda3"],
            ["sfdisk", "--delete", "/dev/sda", "3"],
            ["udevadm", "settle"],
        ], self.out)
        self.assertEqual({c[-1] for c in self.cleanup_wipes()}, {"/dev/sda2", "/dev/sda3"})

    def test_reused_leftovers_are_not_wiped_by_cleanup(self):
        self.crash()
        (self.d.base / "fail-system").touch()
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertEqual(self.deletes(), [], self.out)
        self.assertEqual(self.cleanup_wipes(), [], self.out)

    def test_cleanup_stops_when_existing_partition_changed(self):
        (self.d.base / "fail-system").touch()
        self.d.cfg["change_old_on_delete"] = False
        # Change the existing partition after creation, before the failure cleanup.
        stub = self.repo / "core/lib/install-system.sh"
        stub.write_text(stub.read_text().replace(
            'if [ -f "$ADV_TEST_DIR/fail-system" ]; then touch "$ADV_TEST_DIR/system-failed"; return 1; fi',
            'if [ -f "$ADV_TEST_DIR/fail-system" ]; then'
            ' python3 -c "import json,os; p=os.environ[\'ADV_TEST_DIR\']+\'/machine.json\'; d=json.load(open(p));'
            ' d[\'sfdisk\'][\'/dev/sda\'][\'partitiontable\'][\'partitions\'][0][\'uuid\']=\'00000000-0000-0000-0000-000000000999\';'
            ' json.dump(d, open(p, \'w\'))"; return 1; fi'))
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("cleanup stopped", r.stderr)
        self.assertIn("changed", r.stderr)
        self.assertEqual(self.deletes(), [], self.out)
        self.assertEqual(len(self.partitions()), 3)

    def test_crash_leftovers_removed_after_confirmation(self):
        state = self.crash()
        text = state.read_text()
        self.assertIn("disk /dev/sda 0000000001 ", text)
        # Decline: nothing is removed.
        r = self.run_exec(answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("left these partitions", r.stdout)
        self.assertEqual(self.deletes(), [])
        self.assertEqual(len(self.partitions()), 3)
        # Remove without the second confirmation: nothing is removed.
        r = self.run_exec(answers=["remove", "yes"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertEqual(self.deletes(), [])
        # Confirmed removal, then the install continues into the freed space.
        r = self.run_exec(answers=["remove", "remove leftovers", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(len(self.deletes()), 2, self.out)
        self.assertEqual(len(self.partitions()), 3)
        self.assertEqual(self.partitions()[0]["uuid"].lower(), "00000000-0000-0000-0000-00000000000b")

    def test_crash_leftovers_reused_after_confirmation(self):
        self.crash()
        before = copy.deepcopy(self.partitions())
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse([c for c in self.commands if c[:2] == ["sfdisk", "--append"]], self.out)
        self.assertEqual(self.deletes(), [])
        # The finished install renames the reused partitions to their neutral role names.
        for part in before:
            if str(part.get("name", "")).startswith("demiarch-"):
                part["name"] = {"esp": "demiArch ESP", "root": "demiArch root"}[part["name"].rsplit("-", 1)[1]]
        self.assertEqual(self.partitions(), before)
        self.assertTrue((self.d.base / "system").exists())
        self.assertEqual(self.esp_state_files(), [])

    def power_loss(self):
        """Crash, then lose both state files, as after a hard power-off before they were synced."""
        self.crash()
        for f in self.esp_state_files():
            f.unlink()
        run_state = self.d.root / "run/demiarch-advanced/created"
        if run_state.exists():
            run_state.unlink()
        self.assertEqual(self.esp_state_files(), [])
        self.assertFalse(run_state.exists())
        self.assertTrue(all(n.startswith("demiarch-") for n in self.names()[1:]), self.names())

    def rename_nodes(self, mapping):
        state = json.loads((self.d.base / "machine.json").read_text())
        table = state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"]
        disk = next(n for n in state["lsblk"]["blockdevices"] if n["path"] == "/dev/sda")
        for entry in table:
            if entry["node"] in mapping:
                entry["name"] = mapping[entry["node"]]
                for child in disk.get("children", []):
                    if child["path"] == entry["node"]:
                        child["partlabel"] = mapping[entry["node"]]
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()

    def test_tags_detected_without_state_files(self):
        self.power_loss()
        r = self.run_exec(answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("left these partitions", r.stdout)
        self.assertIn("/dev/sda2", r.stdout)
        self.assertIn("/dev/sda3", r.stdout)
        self.assertNotIn("not enough unallocated space", self.out)
        self.assertEqual(self.deletes(), [])
        self.assertEqual(len(self.partitions()), 3)

    def test_untagged_foreign_partition_is_never_a_leftover(self):
        self.power_loss()
        # The root partition lost its tag and now looks like a foreign partition.
        self.rename_nodes({"/dev/sda3": "Linux filesystem"})
        before = copy.deepcopy(self.partitions())
        r = self.run_exec(answers=["remove", "remove leftovers", "understood", "/dev/sda"])
        self.assertIn("left these partitions", r.stdout)
        self.assertIn("PARTUUID", r.stdout)
        listed = [l for l in r.stdout.splitlines() if "PARTUUID" in l]
        # The remove confirmation repeats the same list.
        self.assertEqual(len(listed), 2, r.stdout)
        self.assertEqual(listed[0], listed[1])
        self.assertIn("/dev/sda2", listed[0])
        self.assertTrue(all("/dev/sda3" not in l for l in listed))
        self.assertEqual(self.deletes(), [["sfdisk", "--delete", "/dev/sda", "2"]], self.out)
        after = self.partitions()
        foreign = [e for e in before if e["node"] == "/dev/sda3"][0]
        self.assertIn(foreign, after)
        self.assertEqual(after[0], before[0])
        for c in self.cleanup_wipes():
            self.assertNotEqual(c[-1], "/dev/sda3")

    def test_partitions_tagged_by_different_runs_are_not_mixed(self):
        self.power_loss()
        names = self.names()
        other = "demiarch-0000abcd-root" if not names[2].startswith("demiarch-0000abcd") else "demiarch-0000abce-root"
        self.rename_nodes({"/dev/sda3": other})
        r = self.run_exec(answers=["remove", "remove leftovers", "understood", "/dev/sda"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("different unfinished Advanced runs", r.stderr)
        self.assertNotIn("left these partitions", r.stdout)
        self.assertEqual(self.deletes(), [], self.out)
        self.assertEqual(self.cleanup_wipes(), [], self.out)
        self.assertEqual(len(self.partitions()), 3)

    def test_remove_from_tags_alone_then_clean_retry(self):
        self.d.cfg["signatures"] = True
        self.power_loss()
        before_existing = copy.deepcopy(self.partitions()[0])
        r = self.run_exec(answers=["remove", "remove leftovers", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        writes = self.writes
        first = writes.index(["sfdisk", "--delete", "/dev/sda", "2"])
        self.assertEqual(writes[first - 1:first + 5], [
            ["wipefs", "-a", "--", "/dev/sda2"],
            ["sfdisk", "--delete", "/dev/sda", "2"],
            ["udevadm", "settle"],
            ["wipefs", "-a", "--", "/dev/sda3"],
            ["sfdisk", "--delete", "/dev/sda", "3"],
            ["udevadm", "settle"],
        ], self.out)
        self.assertEqual(self.partitions()[0], before_existing)
        # The retry formatted the new partitions again; it was not refused by a leftover signature.
        self.assertNotIn("existing signature", self.out)
        self.assertEqual(len(self.partitions()), 3)
        self.assertEqual(self.names()[1:], ["demiArch ESP", "demiArch root"])

    def test_reuse_from_tags_alone(self):
        self.power_loss()
        before = copy.deepcopy(self.partitions())
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("left these partitions", r.stdout)
        self.assertFalse([c for c in self.commands if c[:2] == ["sfdisk", "--append"]], self.out)
        self.assertEqual(self.deletes(), [])
        self.assertEqual([e["uuid"] for e in self.partitions()], [e["uuid"] for e in before])
        self.assertEqual(self.names(), [before[0].get("name", ""), "demiArch ESP", "demiArch root"])
        self.assertTrue((self.d.base / "system").exists())

    def test_tags_cleared_after_success(self):
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.names()[1:], ["demiArch ESP", "demiArch root"])
        self.assertFalse(any(n.startswith("demiarch-") for n in self.names()))
        # A later Advanced run does not offer the finished system's partitions as leftovers.
        self.reload_machine()
        r = self.run_exec(answers=["no"])
        self.assertNotIn("left these partitions", r.stdout)

    def test_table_flushed_before_mkfs(self):
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        cmds = self.commands
        append = next(i for i, c in enumerate(cmds) if c[:2] == ["sfdisk", "--append"])
        flush = next(i for i, c in enumerate(cmds) if c[:2] == ["blockdev", "--flushbufs"])
        mkfs = next(i for i, c in enumerate(cmds) if c[0].startswith("mkfs"))
        self.assertLess(append, flush)
        self.assertLess(flush, mkfs)
        self.assertIn('name="demiarch-', cmds[append][-1])

    def set_names(self, roles):
        """Rename the created partitions in the mock tables: roles maps role to a new name."""
        state = json.loads((self.d.base / "machine.json").read_text())
        table = state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"]
        disk = next(n for n in state["lsblk"]["blockdevices"] if n["path"] == "/dev/sda")
        for entry in table:
            name = entry.get("name", "")
            role = name.rsplit("-", 1)[-1]
            if name.startswith("demiarch-") and role in roles:
                entry["name"] = roles[role]
                for child in disk.get("children", []):
                    if child["path"] == entry["node"]:
                        child["partlabel"] = roles[role]
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()

    def names(self):
        return [e.get("name", "") for e in self.partitions()]

    def test_mismatched_state_file_is_ignored(self):
        state = self.crash()
        lines = []
        for line in state.read_text().splitlines():
            if line.startswith("disk "):
                parts = line.split(" ")
                parts[2] = "9999999999"
                line = " ".join(parts)
            lines.append(line)
        state.write_text("\n".join(lines) + "\n")
        # Simulate a reboot, which clears /run and leaves only the copy on the ESP.
        run_state = self.d.root / "run/demiarch-advanced/created"
        if run_state.exists():
            run_state.unlink()
        # The GPT tags still identify the leftovers on this disk, whatever the state file says.
        r = self.run_exec(answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("left these partitions", r.stdout)
        self.assertEqual(self.deletes(), [])
        # Without the tags (a record from an older version), the mismatched state file is ignored.
        self.reload_machine()
        self.set_names({"esp": "demiArch ESP", "root": "demiArch root"})
        r = self.run_exec(answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("written for a different disk", r.stderr)
        self.assertNotIn("left these partitions", r.stdout)
        self.assertEqual(self.deletes(), [])
        self.assertEqual(len(self.partitions()), 3)


    def test_cleanup_never_wipes_existing_kept_or_formatted_partitions(self):
        self.existing_setup()
        (self.d.base / "fail-system").touch()
        r = self.existing_run("/ /dev/sda1 format", "/home /dev/sda2 keep", "swap /dev/sda3 format")
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertEqual(self.deletes(), [["sfdisk", "--delete", "/dev/sda", "5"]], self.out)
        # Only the partition created by this run (/dev/sda5) is wiped before its removal.
        self.assertEqual(self.cleanup_wipes(), [["wipefs", "-a", "--", "/dev/sda5"]], self.out)
        writes = self.writes
        i = writes.index(["sfdisk", "--delete", "/dev/sda", "5"])
        self.assertEqual(writes[i - 1], ["wipefs", "-a", "--", "/dev/sda5"], self.out)

    def test_failed_install_with_existing_partitions_removes_only_created(self):
        self.existing_setup()
        before = copy.deepcopy(self.d.table("/dev/sda")["partitions"])
        old_home_uuid = self.d.cfg["blkid"]["/dev/sda2"]["UUID"]
        (self.d.base / "fail-system").touch()
        r = self.existing_run("/ /dev/sda1 format", "/home /dev/sda2 keep", "swap /dev/sda3 format")
        self.assertNotEqual(r.returncode, 0, self.out)
        # Only the newly created /boot partition (/dev/sda5) is removed;
        # formatted-existing (/ and swap) and kept (/home) partitions remain.
        self.assertEqual(self.deletes(), [["sfdisk", "--delete", "/dev/sda", "5"]], self.out)
        self.assertEqual(self.partitions(), before)
        final = json.loads((self.d.base / "machine.json").read_text())
        self.assertEqual(final["blkid"]["/dev/sda2"]["UUID"], old_home_uuid)
        self.assertIn("Removed the partitions created by this failed run:", r.stderr)
        self.assertEqual(r.stderr.count("PARTUUID "), 1, r.stderr)
        self.assertIn("Every partition that existed before this run is unchanged.", r.stderr)

    def completion_files(self):
        base = self.d.root / "demiarch-advanced-completed"
        return sorted(base.iterdir()) if base.exists() else []

    def assert_not_offered(self, message):
        before = copy.deepcopy(self.partitions())
        for answer in ("remove", "reuse"):
            self.reload_machine()
            r = self.run_exec(answers=[answer, "remove leftovers", "no"])
            self.assertIn(message, self.out)
            self.assertNotIn("left these partitions", r.stdout)
            self.assertEqual(self.writes, [], self.out)
            self.assertEqual(self.partitions(), before)

    def test_rename_failure_after_success_never_offers_leftovers(self):
        self.d.cfg["fail"] = "sfdisk-part-label"
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("could not rename", r.stderr)
        self.assertEqual(self.deletes(), [])
        self.assertTrue(all(re.fullmatch(r"demiarch-[0-9a-f]{8}-(esp|root)", n)
                            for n in self.names()[1:]), self.names())
        runid = self.names()[1].split("-")[1]
        self.assertEqual(len(self.completion_files()), 2)
        for marker in self.completion_files():
            self.assertIn("run " + runid, marker.read_text())
        self.assert_not_offered("This looks like a finished install")

        # Stale state files must not bring the completed install back as leftovers.
        run_state = self.d.root / "run/demiarch-advanced/created"
        run_state.parent.mkdir(parents=True, exist_ok=True)
        esp = self.partitions()[1]
        state = "demiarch-advanced-created 1\n"
        for entry in self.partitions()[1:]:
            role = "/boot" if entry["node"] == esp["node"] else "/"
            state += (f'new {entry["uuid"].upper()} /dev/sda {role} '
                      f'{entry["start"]} {entry["size"]} {entry["type"]}\n')
        run_state.write_text(state)
        self.assert_not_offered("This looks like a finished install")
        self.rename_nodes({"/dev/sda2": "demiArch ESP", "/dev/sda3": "demiArch root"})
        self.assert_not_offered("This looks like a finished install")

    def test_completion_marker_present_with_tags(self):
        self.power_loss()
        for node in (102, 103):
            with self.subTest(node=node):
                marker = self.d.root / "demiarch-advanced-completed" / str(uuid.UUID(int=node)).upper()
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("demiarch-advanced-completed 1\n")
                self.assert_not_offered("This looks like a finished install")
                marker.unlink()
        # Without the marker, the same partitions are still available for recovery.
        self.reload_machine()
        r = self.run_exec(answers=["no"])
        self.assertIn("left these partitions", r.stdout)

    def test_leftover_prompt_shows_sizes_labels_and_filesystems(self):
        self.crash()
        state = json.loads((self.d.base / "machine.json").read_text())
        state["blkid"]["/dev/sda2"] = {"TYPE": "vfat"}
        state["blkid"]["/dev/sda3"] = {"TYPE": "btrfs"}
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()
        names = self.names()
        r = self.run_exec(answers=["remove", "no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertEqual(self.writes, [], self.out)
        # Both the shared reuse/remove prompt and the final removal confirmation list them.
        self.assertEqual(r.stdout.count("GPT label"), 4, r.stdout)
        for text in (
            f'/dev/sda2  PARTUUID {str(uuid.UUID(int=102)).upper()}  (/boot)  1 GiB  GPT label "{names[1]}"  filesystem vfat',
            f'/dev/sda3  PARTUUID {str(uuid.UUID(int=103)).upper()}  (/)  25 GiB  GPT label "{names[2]}"  filesystem btrfs',
        ):
            self.assertEqual(r.stdout.count(text), 2, r.stdout)

    def test_tagged_partitions_with_unexpected_layout_are_not_leftovers(self):
        self.power_loss()
        original = json.loads((self.d.base / "machine.json").read_text())
        cases = {
            "wrong-type": "does not match its role",
            "duplicate-role": "more than one partition has the role",
            "unaligned": "unexpected start or size",
        }
        for change, message in cases.items():
            with self.subTest(change=change):
                state = copy.deepcopy(original)
                table = state["sfdisk"]["/dev/sda"]["partitiontable"]
                entry = table["partitions"][1]
                disk = next(n for n in state["lsblk"]["blockdevices"] if n["path"] == "/dev/sda")
                child = next(n for n in disk["children"] if n["path"] == entry["node"])
                if change == "wrong-type":
                    entry["type"] = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
                    child["parttype"] = entry["type"].lower()
                elif change == "duplicate-role":
                    # Make both new partitions look like the ESP of the same run.
                    other = table["partitions"][2]
                    other["name"] = entry["name"]
                    other["type"] = entry["type"]
                    other_child = next(n for n in disk["children"] if n["path"] == other["node"])
                    other_child["partlabel"] = other["name"]
                    other_child["parttype"] = other["type"].lower()
                else:
                    root = table["partitions"][2]
                    root["start"] += 8
                    root["size"] -= 8
                    root_child = next(n for n in disk["children"] if n["path"] == root["node"])
                    root_child["start"] = root["start"] * disk["log-sec"] // 512
                    root_child["size"] = root["size"] * disk["log-sec"]
                (self.d.base / "machine.json").write_text(json.dumps(state))
                self.reload_machine()
                self.assert_not_offered(message)

    def test_real_completion_detection_mounts_read_only(self):
        source = (planner.REPO / "core/lib/install-system.sh").read_text()
        self.assertLess(source.index("ax_mark_completed"), source.index("umount -R /mnt"))

        work = self.d.base / "real-probe"
        work.mkdir()
        script = work / "probe.sh"

        script.write_text(r"""
set -euo pipefail
source "$1/core/lib/advanced-disks.sh"
source "$1/core/lib/advanced-disks-exec.sh"
AD_ROOT=''
declare -A AD_DEV=() AD_B=()
PROBE=$2
adv_blkid() {
  AD_B_FOUND=1
  case $1 in
    /dev/fake-esp) AD_B=([TYPE]=vfat) ;;
    /dev/fake-root) AD_B=([TYPE]=btrfs) ;;
    *) AD_B_FOUND=0; AD_B=() ;;
  esac
}
mount() {
  printf 'mount %s\n' "QQ*" >> "$PROBE/log"
  local args=("QQ@")
  local target=QQ{args[-1]} dev=QQ{args[-2]}
  [[ $dev != -- ]] || return 99
  if [[ $dev == /dev/fake-root ]]; then
    mkdir -p "$target/@/etc"
    if [[ -f $PROBE/completed ]]; then echo done > "$target/@/etc/demiarch-advanced-run"; fi
  else
    touch "$target/seen"
    if [[ -f $PROBE/completed ]]; then echo done > "$target/.demiarch-advanced-run"; fi
  fi
}
umount() {
  printf 'umount %s\n' "QQ*" >> "$PROBE/log"
  local args=("QQ@")
  local target=QQ{args[-1]}
  rm -rf -- "$target/@" "$target/seen" "$target/.demiarch-advanced-run"
}
for part in /dev/fake-esp /dev/fake-root /dev/fake-empty; do
  case $part in
    /dev/fake-esp) role=/boot ;;
    *) role=/ ;;
  esac
  ax_read_completion UUID "$part" "$role"
  printf '%s before %s\n' "$part" "$AX_MARK"
  touch "$PROBE/completed"
  ax_read_completion UUID "$part" "$role"
  printf '%s after %s\n' "$part" "$AX_MARK"
  rm -f "$PROBE/completed"
done
""".replace("QQ", "$"))
        r = subprocess.run(["bash", str(script), str(planner.REPO), str(work)],
                           text=True, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for line in ("/dev/fake-esp before none", "/dev/fake-esp after found",
                     "/dev/fake-root before none", "/dev/fake-root after found",
                     "/dev/fake-empty after none"):
            self.assertIn(line, r.stdout)
        log = (work / "log").read_text().splitlines()
        mounts = [line for line in log if line.startswith("mount ")]
        self.assertEqual(len(mounts), 4, log)
        self.assertEqual(len([line for line in log if line.startswith("umount ")]), 4, log)
        for line in mounts:
            self.assertIn("-o ro,", line)
        self.assertNotIn("/dev/fake-empty", "\n".join(log))


    def test_existing_partition_markers_on_format_and_keep(self):
        markers = self.d.root / "demiarch-advanced-completed"
        markers.mkdir(parents=True, exist_ok=True)
        existing = [str(uuid.UUID(int=0x200 + n)).upper() for n in range(1, 5)]
        for home, swap in (("keep", "keep"), ("format", "format"), ("format", "keep")):
            with self.subTest(home=home, swap=swap):
                for f in markers.iterdir():
                    f.unlink()
                for key in existing:
                    (markers / key).write_text("previous marker\n")
                self.existing_setup()
                before = copy.deepcopy(self.d.table("/dev/sda")["partitions"])
                self.d.cfg["fail"] = "sfdisk-part-label"
                r = self.existing_run("/ /dev/sda1 format", "/home /dev/sda2 " + home,
                                      "swap /dev/sda3 " + swap)
                self.assertEqual(r.returncode, 0, self.out)

                preserved = [existing[3]]
                if home == "keep":
                    preserved.append(existing[1])
                if swap == "keep":
                    preserved.append(existing[2])
                created = self.partitions()[4:]
                self.assertEqual(len(created), 1)
                self.assertEqual(self.partitions()[:4], before)
                renames = [c for c in self.writes if c[:2] == ["sfdisk", "--part-label"]]
                self.assertEqual(renames, [["sfdisk", "--part-label", "/dev/sda", "5", "demiArch ESP"]])
                own = created[0]["uuid"].upper()
                self.assertEqual(sorted(f.name for f in markers.iterdir()), sorted(preserved + [own]), self.out)
                for key in preserved:
                    self.assertEqual((markers / key).read_text(), "previous marker\n")
                self.assertEqual((markers / own).read_text().splitlines()[2:], ["part " + own])

    def test_kept_existing_marker_does_not_block_unfinished_recovery(self):
        self.existing_setup()
        markers = self.d.root / "demiarch-advanced-completed"
        markers.mkdir(parents=True, exist_ok=True)
        kept = markers / str(uuid.UUID(int=0x202)).upper()
        kept.write_text("previous marker\n")
        plan = ("/ /dev/sda1 format", "/home /dev/sda2 keep", "swap /dev/sda3 format")
        r = self.existing_run(*plan, extra={"DEMIARCH_ADVANCED_CRASH": "1"})
        self.assertEqual(r.returncode, 137, self.out)
        self.reload_machine()
        # Refresh the simulated lsblk metadata, as a later boot would.
        for node in planner.walk(self.d.cfg["lsblk"]["blockdevices"]):
            info = self.d.cfg["blkid"].get(node["path"], {})
            if node.get("type") == "part" and "UUID" in info:
                node.update(uuid=info["UUID"], fstype=info["TYPE"], label=info.get("LABEL"))
        before = copy.deepcopy(self.partitions())
        r = self.existing_run(*plan, answers=["remove", "no"])
        self.assertIn("left these partitions", r.stdout, self.out)
        self.assertNotIn("This looks like a finished install", self.out)
        self.assertEqual(self.writes, [], self.out)
        self.assertEqual(self.partitions(), before)
        self.assertEqual(kept.read_text(), "previous marker\n")

    def test_real_completion_writer_skips_existing_partitions(self):
        source = (planner.REPO / "core/lib/advanced-disks-exec.sh").read_text()
        start = source.index("ax_mark_completed() {")
        function = source[start:source.index("\n}\n", start) + 3]
        work = self.d.base / "real-writer"
        paths = {"/": "etc/demiarch-advanced-run", "/boot": "boot/.demiarch-advanced-run",
                 "/home": "home/.demiarch-advanced-run"}
        redirected = function.replace("/mnt", str(work))
        self.assertNotIn("/mnt", redirected)
        script = """
set -euo pipefail
source "$1/core/lib/advanced-disks.sh"
source "$1/core/lib/advanced-disks-exec.sh"
AX_LOG=$2/log
AX_RUN_ID=1234abcd
ax_test_hook() { return 1; }
ax_table_names() { return 1; }
mountpoint() { return 0; }
sync() { return 0; }
""" + redirected + """
AX_CREATED=()
n=0
shift 2
for role in QQ@; do
  n=$((n + 1))
  AX_CREATED+=("UUID$n /dev/fake $role 2048 2048 type")
done
ax_mark_completed
""".replace("QQ@", '"$@"')
        for directory in ("", "etc", "boot", "home"):
            (work / directory).mkdir(parents=True, exist_ok=True)
        path = self.d.base / "real-writer.sh"
        path.write_text(script)
        cases = [
            (["/boot", "/", "/home", "swap"], {"/", "/boot", "/home"}),
            (["/boot", "/home"], {"/boot", "/home"}),
            (["/boot"], {"/boot"}),
            (["/"], {"/"}),
            ([], set()),
        ]
        for roles, marked in cases:
            with self.subTest(roles=roles):
                for relative in paths.values():
                    f = work / relative
                    if f.exists():
                        f.unlink()
                r = subprocess.run(["bash", str(path), str(planner.REPO), str(work)] + roles,
                                   text=True, capture_output=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stderr, "")
                actual = {role for role, relative in paths.items() if (work / relative).exists()}
                self.assertEqual(actual, marked)

    def installed_content(self, node, relative, text="content\n"):
        path = (self.d.root / "demiarch-advanced-content" / str(uuid.UUID(int=node)).upper()
                / relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def clear_installed_content(self):
        shutil.rmtree(self.d.root / "demiarch-advanced-content", ignore_errors=True)
        for f in self.completion_files():
            f.unlink()

    def test_working_install_renamed_back_without_marker_is_protected(self):
        r = self.run_exec()
        self.assertEqual(r.returncode, 0, self.out)
        runid = "1234abcd"
        cases = [
            # Only the root is renamed back, as in the reported case.
            ({"/dev/sda3": f"demiarch-{runid}-root"},
             [(103, "@/etc/os-release")]),
            # Only the finalized ESP shows the bootloader.
            ({"/dev/sda3": f"demiarch-{runid}-root"},
             [(102, "EFI/arch-limine/BOOTX64.EFI")]),
            # An older install retained both tags and has no completion marker.
            ({"/dev/sda2": f"demiarch-{runid}-esp", "/dev/sda3": f"demiarch-{runid}-root"},
             [(103, "@/etc/os-release"), (102, "limine.conf")]),
            ({"/dev/sda2": f"demiarch-{runid}-esp"},
             [(102, "loader/entries/other.conf")]),
        ]
        for mapping, files in cases:
            with self.subTest(mapping=mapping, files=files):
                self.clear_installed_content()
                state = {"/dev/sda2": "demiArch ESP", "/dev/sda3": "demiArch root"}
                state.update(mapping)
                self.rename_nodes(state)
                for node, relative in files:
                    self.installed_content(node, relative, "ID=other\n")
                before = copy.deepcopy(self.partitions())
                self.reload_machine()
                r = self.run_exec(answers=["remove", "remove leftovers", "no"])
                self.assertNotEqual(r.returncode, 0, self.out)
                self.assertIn("This looks like a finished install", self.out)
                self.assertIn("GPT label", r.stdout)
                self.assertIn("filesystem", r.stdout)
                self.assertIn("GiB", r.stdout)
                self.assertIn(next(iter(mapping)), r.stdout)
                self.assertNotIn("left these partitions", r.stdout)
                self.assertNotIn("Type  reuse", r.stdout)
                self.assertEqual(self.writes, [], self.out)
                self.assertEqual(self.partitions(), before)

    def test_crashed_run_with_os_release_and_no_bootloader_is_offered(self):
        self.power_loss()
        os_release = self.installed_content(103, "usr/lib/os-release", "ID=arch\n")
        etc = os_release.parents[2] / "etc"
        etc.mkdir()
        (etc / "os-release").symlink_to("../usr/lib/os-release")
        self.installed_content(102, "vmlinuz-linux")
        self.installed_content(102, "initramfs-linux.img")
        (self.d.root / "demiarch-advanced-content" / str(uuid.UUID(int=102)).upper()
         / "EFI/BOOT").mkdir(parents=True)
        self.assertEqual(self.completion_files(), [])
        r = self.run_exec(answers=["no"])
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("left these partitions", r.stdout, self.out)
        self.assertIn("/dev/sda2", r.stdout)
        self.assertIn("/dev/sda3", r.stdout)
        self.assertNotIn("finished install", self.out)
        self.assertEqual(self.writes, [], self.out)

    def test_successful_reuse_clears_all_recovery_state(self):
        self.crash()
        run_state = self.d.root / "run/demiarch-advanced/created"
        self.assertEqual(len(self.esp_state_files()), 1)
        self.assertTrue(run_state.exists())
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.esp_state_files(), [])
        self.assertFalse(run_state.exists())
        self.assertEqual(self.names()[1:], ["demiArch ESP", "demiArch root"])

        # Without any completion marker, cleared records alone must keep it from returning.
        for f in self.completion_files():
            f.unlink()
        self.reload_machine()
        r = self.run_exec(answers=["no"])
        self.assertNotIn("left these partitions", r.stdout)
        self.assertNotIn("finished install", self.out)
        self.assertEqual(self.deletes(), [])

    def test_real_finalization_clears_esp_before_unmount_and_after(self):
        source = (planner.REPO / "core/lib/install-system.sh").read_text()
        self.assertLess(source.index("ax_mark_completed"), source.index("ax_forget_state"))
        self.assertLess(source.index("ax_forget_state"), source.index("umount -R /mnt"))
        lib = (planner.REPO / "core/lib/advanced-disks-exec.sh").read_text()
        end = lib[lib.index("  ax_prepare_system_install"):]
        self.assertLess(end.index("ax_forget_state"), end.index("ax_clear_tags"))

        a = lib.index("ax_forget_state() {")
        function = lib[a:lib.index("\n}\n", a) + 3]
        work = self.d.base / "real-cleanup"
        boot = work / "mnt/boot"
        boot.mkdir(parents=True)
        script = r"""
set -euo pipefail
source "$1/core/lib/advanced-disks.sh"
source "$1/core/lib/advanced-disks-exec.sh"
WORK=$2
AD_ROOT=''
AX_LOG=$WORK/log
AX_REUSE=$3
AX_CREATED=("UUID /dev/fake /boot 2048 2048 type" "UUID2 /dev/fake / 4096 4096 type")
MOUNT_MODE=$4
ax_test_hook() { return 1; }
ax_run_state() { printf '%s/run-state' "$WORK"; }
ax_find_partuuid() { AX_FOUND_PART=/dev/fake-esp; }
mountpoint() { [[ $MOUNT_MODE == mounted ]]; }
mount() {
  local target
  for target in "$@"; do :; done
  printf 'mount %s\n' "$*" >> "$WORK/commands"
  cp -a "$WORK/mnt/boot/." "$target/"
}
umount() {
  local target
  for target in "$@"; do :; done
  printf 'umount %s\n' "$*" >> "$WORK/commands"
  rm -rf -- "$WORK/mnt/boot"
  mkdir -p "$WORK/mnt/boot"
  cp -a "$target/." "$WORK/mnt/boot/"
  find "$target" -mindepth 1 -delete
}
sync() { :; }
"""
        path = self.d.base / "real-cleanup.sh"
        path.write_text(script + function.replace("/mnt", str(work / "mnt")) + "\nax_forget_state\n")
        for reuse in ("0", "1"):
            for mode in ("mounted", "unmounted"):
                with self.subTest(reuse=reuse, mode=mode):
                    (boot / ".demiarch-advanced-created").write_text("demiarch-advanced-created 1\n")
                    (boot / "limine.conf").write_text("keep\n")
                    (work / "run-state").write_text("state\n")
                    r = subprocess.run(["bash", str(path), str(planner.REPO), str(work), reuse, mode],
                                       text=True, capture_output=True, timeout=30)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertEqual(r.stderr, "")
                    self.assertFalse((boot / ".demiarch-advanced-created").exists())
                    self.assertFalse((work / "run-state").exists())
                    self.assertEqual((boot / "limine.conf").read_text(), "keep\n")


    # --- Reuse plans leftovers as existing partitions, even with signatures ---

    def signature_leftovers(self):
        """Power loss with the filesystems still on the tagged leftovers (vfat ESP, btrfs root)."""
        self.power_loss()
        state = json.loads((self.d.base / "machine.json").read_text())
        disk = next(n for n in state["lsblk"]["blockdevices"] if n["path"] == "/dev/sda")
        parts = state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"]
        for entry, fs in ((parts[1], "vfat"), (parts[2], "btrfs")):
            child = next(c for c in disk["children"] if c["path"] == entry["node"])
            state["blkid"]["/dev/sda@%d" % (child["start"] * 512)] = {"TYPE": fs}
            state["blkid"][entry["node"]] = {"TYPE": fs}
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()

    def offset_signatures(self):
        state = json.loads((self.d.base / "machine.json").read_text())
        return {k: v for k, v in state["blkid"].items() if "@" in k}

    def test_reuse_with_signatures_reformats_leftovers_in_place(self):
        self.signature_leftovers()
        self.assertEqual(len(self.offset_signatures()), 2)
        before = copy.deepcopy(self.partitions())
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertNotIn("existing signature", self.out)
        self.assertIn("left these partitions", r.stdout)
        # The review names the existing leftover partitions, not new ones.
        self.assertIn(before[1]["node"], r.stdout)
        self.assertFalse([c for c in self.commands if c[:2] == ["sfdisk", "--append"]], self.out)
        self.assertEqual(self.deletes(), [])
        formatted = [c[-1] for c in self.commands if c[0] in ("mkfs.fat", "mkfs.btrfs")]
        self.assertEqual(formatted, [before[1]["node"], before[2]["node"]], self.out)
        self.assertEqual([e["uuid"] for e in self.partitions()], [e["uuid"] for e in before])
        self.assertEqual([(e["start"], e["size"]) for e in self.partitions()],
                         [(e["start"], e["size"]) for e in before])
        self.assertEqual(self.names(), [before[0].get("name", ""), "demiArch ESP", "demiArch root"])
        self.assertEqual(self.esp_state_files(), [])
        self.assertTrue((self.d.base / "system").exists())

    def test_signature_outside_leftovers_still_refuses(self):
        # A signature in free space that no leftover occupies still stops a fresh plan.
        state = self.d.cfg
        state["blkid"]["/dev/sda@%d" % (4196352 * 512)] = {"TYPE": "vfat"}
        r = self.run_exec()
        self.assertNotEqual(r.returncode, 0, self.out)
        self.assertIn("existing signature (vfat)", self.out)
        self.assertEqual(self.writes, [], self.out)

    def test_reuse_does_not_exempt_a_signature_beside_the_leftovers(self):
        # Leftovers are reused in place; a signature in other free space is not touched,
        # and nothing is planned there.
        self.signature_leftovers()
        state = json.loads((self.d.base / "machine.json").read_text())
        root = state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"][2]
        gap = (root["start"] + root["size"] + 2048) * 512
        state["blkid"]["/dev/sda@%d" % gap] = {"TYPE": "ext4"}
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()
        r = self.run_exec(answers=["reuse", "understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("/dev/sda@%d" % gap, self.offset_signatures())
        self.assertFalse([c for c in self.commands if c[:2] == ["sfdisk", "--append"]], self.out)

    def test_changed_leftover_partuuid_is_not_exempted(self):
        # Recorded by the state file, but the ESP now has another PARTUUID: it is not a
        # verified leftover, so it is neither offered nor reused, and it stays untouched.
        self.crash()
        state = json.loads((self.d.base / "machine.json").read_text())
        esp = state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"][1]
        disk = next(n for n in state["lsblk"]["blockdevices"] if n["path"] == "/dev/sda")
        new_uuid = str(uuid.UUID(int=0xABCDEF))
        esp["uuid"] = new_uuid
        key = None
        for c in disk["children"]:
            if c["path"] == esp["node"]:
                c["partuuid"] = new_uuid
                key = "/dev/sda@%d" % (c["start"] * 512)
                state["blkid"][key] = {"TYPE": "vfat"}
                state["blkid"][esp["node"]] = {"TYPE": "vfat"}
        for entry in state["sfdisk"]["/dev/sda"]["partitiontable"]["partitions"]:
            entry.pop("name", None)
        for c in disk["children"]:
            c.pop("partlabel", None)
        (self.d.base / "machine.json").write_text(json.dumps(state))
        self.reload_machine()
        before = copy.deepcopy(self.partitions())
        node = before[1]["node"]
        number = str(2)
        r = self.run_exec(answers=["understood", "/dev/sda"])
        self.assertEqual(r.returncode, 0, self.out)
        self.assertNotIn("left these partitions", r.stdout)
        self.assertNotIn("Type  reuse", r.stdout)
        self.assertNotIn("reusing the partitions", self.out)
        self.assertIn("missing or changed", r.stderr)
        self.assertIn("ignoring the record of an earlier Advanced run", r.stderr)
        untouched = r.stdout.split("Disk /dev/sda", 1)[1].split("Untouched:", 1)[1]
        untouched = untouched.split("Disk /dev/sdb", 1)[0]
        self.assertIn("    %s:" % node, untouched)
        for c in self.writes:
            self.assertNotIn(node, c, self.out)
            if c[:2] == ["sfdisk", "--append"]:
                for spec in c[-1].splitlines():
                    index, fields = spec.split(":", 1)
                    self.assertNotEqual(index.strip(), number, self.out)
                    values = dict(x.strip().split("=", 1) for x in fields.split(",") if "=" in x)
                    start, size = int(values["start"]), int(values["size"])
                    self.assertTrue(start + size <= before[1]["start"]
                                    or start >= before[1]["start"] + before[1]["size"], self.out)
            elif c[0] == "sfdisk":
                self.assertNotEqual(c[1], "--delete", self.out)
                if c[1] == "--part-label":
                    self.assertNotEqual(c[3], number, self.out)
        self.assertEqual(self.deletes(), [])
        self.assertEqual(self.partitions()[:len(before)], before, self.out)
        after = json.loads((self.d.base / "machine.json").read_text())
        self.assertEqual(after["blkid"][key], {"TYPE": "vfat"})
        self.assertEqual(after["blkid"][node], {"TYPE": "vfat"})



if __name__ == "__main__":
    unittest.main(verbosity=2)
