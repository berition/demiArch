#!/usr/bin/env python3
"""Shared ESP installation against a FAT32 image file, using mtools only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]

EFI_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
p = Path(os.environ["TEST_BASE"]) / "efi.json"
d = json.loads(p.read_text())
a = sys.argv[1:]
if "--create" in a:
    d["entries"].append(["Boot0007", a[a.index("--label") + 1], a[a.index("--loader") + 1]])
    d["order"] = ["0007"] if os.environ.get("DROP_ORDER") else ["0007"] + d["order"]
    p.write_text(json.dumps(d))
elif "--bootorder" in a:
    d["order"] = a[a.index("--bootorder") + 1].split(",")
    d["restored"] = True
    p.write_text(json.dumps(d))
else:
    print("BootCurrent: 0001")
    if d["order"]:
        print("BootOrder: " + ",".join(d["order"]))
    for num, label, loader in d["entries"]:
        print(num + "* " + label + "\t" + loader)
'''


class SharedEspInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-shared-esp-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.esp = self.root / "boot"
        self.image = self.base / "esp.img"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.root.mkdir()
        self.env = dict(os.environ, LC_ALL="C", MTOOLS_SKIP_CHECK="1",
                        PATH=f"{self.bin}:{os.environ['PATH']}",
                        TEST_BASE=str(self.base), REPO=str(REPO))
        for name in ("mkfs", "mkfs.fat", "wipefs", "sfdisk", "losetup", "mount"):
            self.stub(name, f'#!/bin/bash\necho "{name} $*" >> "$TEST_BASE/forbidden"\nexit 99\n')
        self.stub("efibootmgr", EFI_STUB)
        (self.base / "efi.json").write_text(json.dumps({
            "order": ["0001", "0003"],
            "entries": [
                ["Boot0001", "Windows Boot Manager", "EFI/Microsoft/Boot/bootmgfw.efi"],
                ["Boot0003", "Other system", "EFI/BOOT/BOOTX64.EFI"],
            ]}))
        with open(self.image, "wb") as f:
            f.truncate(128 * 1024 * 1024)
        self.run_cmd("mformat", "-i", self.image, "-F", "-v", "ESP", "::")
        for d in ("::/EFI", "::/EFI/Microsoft", "::/EFI/Microsoft/Boot", "::/EFI/BOOT"):
            self.run_cmd("mmd", "-i", self.image, d)
        seed = {
            "/EFI/Microsoft/Boot/bootmgfw.efi": b"Windows boot manager test content\x00\x01",
            "/EFI/BOOT/BOOTX64.EFI": b"fallback boot loader test content\x00\x02",
            "/EFI/Microsoft/Boot/BCD": bytes(range(256)) * 8,
            "/limine.conf": b"another system's boot configuration\n",
            "/amd-ucode.img": b"another system's AMD microcode\n",
            "/intel-ucode.img": b"another system's Intel microcode\n",
            "/vmlinuz-linux": b"another system's kernel\n",
        }
        for dest, data in seed.items():
            src = self.base / "seed"
            src.write_bytes(data)
            self.run_cmd("mcopy", "-o", "-i", self.image, src, "::" + dest)
        self.before = self.hashes()
        self.write("etc/mkinitcpio.conf", "HOOKS=(base udev)\n")
        self.write("etc/pacman.conf", "[options]\nParallelDownloads = 5\n\n[core]\n")
        self.kernel("linux", b"linux kernel 1")
        self.kernel("linux-lts", b"lts kernel 1")
        self.write("usr/share/limine/BOOTX64.EFI", b"Limine 1")
        self.write("boot/amd-ucode.img", b"AMD microcode 1")
        self.write("boot/intel-ucode.img", b"Intel microcode 1")
        self.write("usr/share/mkinitcpio/hook.preset", """ALL_kver="/boot/vmlinuz-%PKGBASE%"
PRESETS=('default')
default_image="/boot/initramfs-%PKGBASE%.img"
#fallback_image="/boot/initramfs-%PKGBASE%-fallback.img"
""")

    def run_cmd(self, *args, check=True, env=None):
        r = subprocess.run([str(a) for a in args], text=True, capture_output=True,
                           env=env or self.env)
        if check and r.returncode:
            self.fail(f"command failed: {str(args[0])}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        return r

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(0o755)

    def write(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            p.write_text(data)
        else:
            p.write_bytes(data)

    def kernel(self, name, data):
        self.write(f"usr/lib/modules/{name}-1/pkgbase", name + "\n")
        self.write(f"usr/lib/modules/{name}-1/vmlinuz", data)

    def hashes(self):
        listing = self.run_cmd("mdir", "-b", "-a", "-s", "-i", self.image, "::/").stdout
        result = {}
        out = self.base / "extracted"
        for line in listing.splitlines():
            line = line.strip()
            if not line or line.endswith("/"):
                continue
            name = line[2:]
            self.run_cmd("mcopy", "-o", "-i", self.image, "::" + name, out)
            result[name] = hashlib.sha256(out.read_bytes()).hexdigest()
        return result

    def extract(self, dest):
        for name in self.before:
            p = dest / name.lstrip("/")
            p.parent.mkdir(parents=True, exist_ok=True)
            self.run_cmd("mcopy", "-o", "-i", self.image, "::" + name, p)

    def bash(self, script, check=True, **env):
        prefix = r'''set -euo pipefail
REPOSITORY_DIRECTORY=$REPO
R=$TEST_BASE/root
source "$REPO/core/lib/shared-esp.sh"
die() { echo "error: $*" >&2; exit 1; }
ad_check_shared_esp() { echo checked >> "$TEST_BASE/checks"; }
HW_MICROCODE=amd-ucode
DEMIARCH_ROOT=$REPO/core
'''
        return self.run_cmd("bash", "-c", prefix + script, check=check,
                            env=dict(self.env, **env))

    def section(self, start, end):
        s = (REPO / "core/lib/install-system.sh").read_text()
        a = s.index(start)
        b = s.index(end, a)
        return s[a:b].replace("/mnt", str(self.root))

    def sync_to_image(self):
        # Transfer changes, including unexpected ones, back to the FAT image.
        current = self.hashes()
        for p in sorted(self.esp.rglob("*")):
            rel = "/" + p.relative_to(self.esp).as_posix()
            if p.is_dir():
                if rel == "/EFI/demiarch" and not any(k.startswith(rel + "/") for k in current):
                    self.run_cmd("mmd", "-i", self.image, "::/EFI/demiarch")
                continue
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            if current.get(rel) != digest:
                self.run_cmd("mcopy", "-o", "-i", self.image, p, "::" + rel)
        present = {"/" + p.relative_to(self.esp).as_posix()
                   for p in self.esp.rglob("*") if p.is_file()}
        for missing in set(current) - present:
            self.run_cmd("mdel", "-i", self.image, "::" + missing)

    def assert_preserved(self):
        after = self.hashes()
        for name, digest in self.before.items():
            self.assertEqual(after.get(name), digest, name)
        extra = set(after) - set(self.before)
        self.assertTrue(extra)
        self.assertTrue(all(n.startswith("/EFI/demiarch/") for n in extra), extra)
        self.assertFalse((self.base / "forbidden").exists())

    def install(self, **env):
        prepared = self.base / "prepared-esp"
        prepared.mkdir()
        self.extract(prepared)
        self.stub("mount", """#!/bin/bash
set -e
echo "$*" >> "$TEST_BASE/mounts"
rm -rf -- "$TEST_BASE/root/boot"
mv -- "$TEST_BASE/prepared-esp" "$TEST_BASE/root/boot"
""")
        self.stub("blkid", """#!/bin/bash
case " $* " in
  *" UUID "*) echo 1234-ABCD ;;
  *" PARTUUID "*) echo aaaa-bbbb ;;
  *) exit 1 ;;
esac
""")
        self.stub("lsblk", "#!/bin/bash\necho aaaa-bbbb\n")
        setup = r'''
log() { :; }
shared_esp=0
ADVANCED_INSTALL=1 ADVANCED_SHARED_ESP=1
ESP=$TEST_BASE/esp.img
AX_MOUNTS=()
declare -A AD_PLAN=([/boot.fsuuid]=1234-ABCD [/boot.partuuid]=AAAA-BBBB)
'''
        mount = self.section("shared_esp=0\n", 'log "Generating fstab"')
        build = self.section('log "Building initramfs"', 'arch-chroot /mnt mkinitcpio -P')
        build_images = r'''
for preset in "$R"/etc/mkinitcpio.d/*.preset; do
  (
    default_image=
    . "$preset"
    printf 'initramfs' > "$R$default_image"
  )
done
shared_esp=1
ROOT_UUID=root-test
KERNEL_EXTRA=
MICROCODE_LINE=
BOOT_DISK=$TEST_BASE/disk.img
ESP_PART=1
'''
        bootloader = self.section('if (( shared_esp )); then\n  shared_esp_bootloader',
                                  '# Recovery boots rescue.target.')
        s = (REPO / "core/lib/install-system.sh").read_text()
        a = s.index('mkdir -p /mnt/etc/pacman.d/hooks\n')
        b = s.index('# The chosen password belongs to the new account')
        firmware = s[a:b].replace("/mnt", str(self.root))
        # The firmware section ends before the password comment; remove the
        # preceding section separator if needed. Both are comments.
        self.bash(setup + mount + '\nsource "$REPO/core/lib/packages.sh"\n'
                  + build + build_images + bootloader + firmware, **env)
        self.sync_to_image()

    def test_install_and_update_preserve_existing_files(self):
        self.install()
        self.assert_preserved()
        after = self.hashes()
        for name in ("vmlinuz-linux", "vmlinuz-linux-lts", "initramfs-linux.img",
                     "initramfs-linux-lts.img", "amd-ucode.img", "intel-ucode.img",
                     "BOOTX64.EFI", "limine.conf"):
            self.assertIn("/EFI/demiarch/" + name, after)
        own = self.esp / "EFI/demiarch"
        self.assertEqual((own / "amd-ucode.img").read_bytes(), b"AMD microcode 1")
        self.assertEqual((own / "intel-ucode.img").read_bytes(), b"Intel microcode 1")
        for line in (own / "limine.conf").read_text().splitlines():
            if "boot():" in line:
                self.assertIn("boot():/EFI/demiarch/", line)
        pacman = (self.root / "etc/pacman.conf").read_text()
        self.assertIn("[options]\nNoExtract = boot/*\nNoUpgrade = boot/*\n", pacman)
        hooks = self.root / "etc/pacman.d/hooks"
        self.assertFalse((hooks / "99-limine-boot.hook").exists())
        self.assertIn("When = PostTransaction", (hooks / "80-demiarch-shared-esp.hook").read_text())
        efi = json.loads((self.base / "efi.json").read_text())
        self.assertEqual(efi["order"], ["0007", "0001", "0003"])
        self.assertEqual(efi["entries"][-1][2], "\\EFI\\demiarch\\BOOTX64.EFI")

        self.kernel("linux", b"linux kernel 2")
        self.kernel("linux-zen", b"zen kernel")
        cache = self.root / "var/cache/pacman/pkg"
        cache.mkdir(parents=True)
        self.stub("pacman", '#!/bin/bash\necho "$3 2-1"\n')
        self.stub("pacman-conf", '#!/bin/bash\necho /var/cache/pacman/pkg/\n')
        for pkg in ("amd-ucode", "intel-ucode"):
            src = self.base / "ucode"
            src.write_bytes((pkg + " updated").encode())
            with tarfile.open(cache / f"{pkg}-2-1-any.pkg.tar", "w") as t:
                t.add(src, arcname=f"boot/{pkg}.img")
        self.write("usr/share/limine/BOOTX64.EFI", b"Limine 2")
        self.bash('se_presets "$R" 1\nse_microcode "$R" amd-ucode intel-ucode\n'
                  'shared_esp_bootloader "$R"\n')
        self.sync_to_image()
        self.assert_preserved()
        self.assertEqual((own / "vmlinuz-linux").read_bytes(), b"linux kernel 2")
        self.assertEqual((own / "vmlinuz-linux-zen").read_bytes(), b"zen kernel")
        self.assertEqual((own / "amd-ucode.img").read_bytes(), b"amd-ucode updated")
        self.assertEqual((own / "intel-ucode.img").read_bytes(), b"intel-ucode updated")
        self.assertIn('/boot/EFI/demiarch/initramfs-linux-zen.img',
                      (self.root / "etc/mkinitcpio.d/linux-zen.preset").read_text())

    def test_restores_dropped_boot_order(self):
        self.install(DROP_ORDER="1")
        efi = json.loads((self.base / "efi.json").read_text())
        self.assertEqual(efi["order"], ["0007", "0001", "0003"])
        self.assertTrue(efi["restored"])
        self.assert_preserved()

    def test_existing_demiarch_directory_is_refused(self):
        shutil.move(self.esp, self.base / "underlying")
        self.esp.mkdir()
        self.extract(self.esp)
        (self.esp / "EFI/DEMIARCH").mkdir()
        (self.esp / "EFI/DEMIARCH/keep").write_bytes(b"keep")
        r = self.bash('shared_esp_populate "$R" "$TEST_BASE/underlying"', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exists", r.stderr)
        self.assertEqual((self.esp / "EFI/DEMIARCH/keep").read_bytes(), b"keep")
        self.assertEqual(self.hashes(), self.before)

    def test_unsafe_preset_is_refused(self):
        shutil.rmtree(self.esp)
        self.esp.mkdir()
        self.extract(self.esp)
        (self.esp / "EFI/demiarch").mkdir()
        self.write("etc/mkinitcpio.d/linux.preset",
                   'ALL_kver="/boot/EFI/Microsoft/Boot/bootmgfw.efi"\n'
                   "PRESETS=('default')\n"
                   'default_image="/boot/initramfs-linux.img"\n')
        r = self.bash('se_presets "$R" 1', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.sync_to_image()
        self.assertEqual(self.hashes(), self.before)

    def test_executor_never_formats_shared_esp(self):
        self.bash(r'''
adv_die() { die "$@"; }
source "$REPO/core/lib/advanced-disks-exec.sh"
declare -gA AD_PLAN=([/boot.part]=/dev/test1 [/boot.action]=share)
AD_MOUNTS=(/boot)
AX_LOG=$TEST_BASE/log
ax_check_all_selected() { :; }
ax_check_selected() { echo selected >> "$TEST_BASE/checks"; }
udevadm() { :; }
ax_format
[[ $(cat "$TEST_BASE/checks") == selected ]]
''')
        self.assertFalse((self.base / "forbidden").exists())

    def test_mount_is_deferred_until_after_pacstrap(self):
        s = (REPO / "core/lib/install-system.sh").read_text()
        self.assertLess(s.index("pacstrap -C"), s.index("shared_esp_mount /mnt"))
        self.assertLess(s.index("shared_esp_mount /mnt"), s.index("genfstab -U /mnt"))


    def test_converge_updates_only_shared_configuration(self):
        self.install()
        own = self.esp / "EFI/demiarch/limine.conf"
        original = own.read_text()
        # Keep only the standard entry, renaming it to the old label.
        standard = original.split("/dA - Fallback")[0].replace("/dA - Standard", "/Arch Linux")
        own.write_text(standard)

        toolbox = self.base / "toolbox"
        (toolbox / "lib").mkdir(parents=True)
        (toolbox / "tools").symlink_to(REPO / "core/tools")
        for p in (REPO / "core/lib").iterdir():
            if p.name != "packages.sh":
                (toolbox / "lib" / p.name).symlink_to(p)
        (toolbox / "lib/packages.sh").write_text(
            'source "$REPO/core/lib/packages.sh"\n'
            'hardware_ensure() { HW_CPU_VENDOR=amd; }\n'
            'kernel_cmdline_extra() { printf " iommu=pt"; }\n')
        self.stub("pacman", "#!/bin/bash\nexit 0\n")
        self.stub("sudo", "#!/bin/sh\nexec \"$@\"\n")
        env = dict(self.env, DEMIARCH_ROOT=str(toolbox), DEMIARCH_DESTDIR=str(self.root),
                   DEMIARCH_SKIP_PACKAGES="1")
        env.pop("DEMIARCH_DRY_RUN", None)
        scripts = ("25-lts-fallback.sh", "26-limine-labels.sh", "30-kernel-options.sh")
        for name in scripts:
            self.run_cmd("bash", REPO / "core/converge.d" / name, env=env)
        config = own.read_text()
        for title in ("/dA - Standard", "/dA - Fallback", "/dA - Recovery"):
            self.assertIn(title, config)
        paths = [line for line in config.splitlines() if "boot():" in line]
        self.assertEqual(len(paths), 9, config)
        self.assertTrue(all("boot():/EFI/demiarch/" in line for line in paths), config)
        commands = [line for line in config.splitlines() if "cmdline:" in line]
        self.assertEqual(len(commands), 3, config)
        self.assertTrue(all("iommu=pt" in line for line in commands), config)
        self.sync_to_image()
        self.assert_preserved()

        # A missing shared configuration must never fall back to another system's file.
        own.unlink()
        for name in scripts:
            self.run_cmd("bash", REPO / "core/converge.d" / name, env=env)
        self.assertFalse(own.exists())
        self.sync_to_image()
        self.assert_preserved()

    def test_limine_install_masks_boot_random_seed(self):
        source = (REPO / "core/lib/install-system.sh").read_text()
        block = self.section("# demiArch boots with Limine, but systemd-boot-random-seed.service",
                             "mkdir -p /mnt/etc/pacman.d/hooks")
        self.assertLess(source.index('log "Installing the Limine bootloader"'),
                        source.index("systemctl --root=/mnt mask systemd-boot-random-seed.service"))
        self.stub("systemctl", """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with open(os.path.join(os.environ["TEST_BASE"], "systemctl-calls"), "a") as f:
    f.write(json.dumps(a) + chr(10))
assert len(a) == 3 and a[0].startswith("--root=")
root = Path(a[0][len("--root="):]) / "etc/systemd/system"
root.mkdir(parents=True, exist_ok=True)
(root / a[2]).symlink_to("/dev/null")
""")
        unit = self.root / "etc/systemd/system/systemd-boot-random-seed.service"
        for shared in (0, 1):
            with self.subTest(shared_esp=shared):
                if unit.is_symlink():
                    unit.unlink()
                self.bash(f"shared_esp={shared}" + chr(10) + block)
                self.assertTrue(unit.is_symlink())
                self.assertEqual(os.readlink(unit), "/dev/null")
        calls = [json.loads(line) for line in
                 (self.base / "systemctl-calls").read_text().splitlines()]
        self.assertEqual(calls, [[f"--root={self.root}", "mask",
                                  "systemd-boot-random-seed.service"]] * 2)

    def test_converge_masks_boot_random_seed_on_limine_installs(self):
        unit = self.root / "etc/systemd/system/systemd-boot-random-seed.service"
        env = dict(self.env, DEMIARCH_ROOT=str(REPO / "core"), DEMIARCH_DESTDIR=str(self.root),
                   DEMIARCH_SKIP_PACKAGES="1")
        env.pop("DEMIARCH_DRY_RUN", None)
        self.stub("sudo", "#!/bin/sh\nexec \"$@\"\n")
        script = REPO / "core/converge.d/26-limine-labels.sh"

        # No Limine configuration: leave the unit alone.
        self.run_cmd("bash", script, env=env)
        self.assertFalse(unit.is_symlink())

        self.write("boot/limine.conf", "/dA - Standard\n    protocol: linux\n    path: boot():/vmlinuz-linux\n")
        self.run_cmd("bash", script, env=dict(env, DEMIARCH_DRY_RUN="1"))
        self.assertFalse(unit.is_symlink())

        self.run_cmd("bash", script, env=env)
        self.assertTrue(unit.is_symlink())
        self.assertEqual(os.readlink(unit), "/dev/null")
        again = self.run_cmd("bash", script, env=env)
        self.assertEqual(os.readlink(unit), "/dev/null")
        self.assertNotIn("masked systemd-boot-random-seed.service", again.stdout)

        # Existing shared-ESP installs get the same mask.
        unit.unlink()
        (self.esp / "limine.conf").unlink()
        self.write("etc/demiarch/shared-esp", "")
        self.write("boot/EFI/demiarch/limine.conf",
                   "/dA - Standard\n    protocol: linux\n    path: boot():/EFI/demiarch/vmlinuz-linux\n")
        self.run_cmd("bash", script, env=env)
        self.assertTrue(unit.is_symlink())
        self.assertEqual(os.readlink(unit), "/dev/null")

if __name__ == "__main__":
    unittest.main(verbosity=2)
