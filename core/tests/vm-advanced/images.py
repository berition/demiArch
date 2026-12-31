#!/usr/bin/env python3
"""Build and inspect the disk images of the Advanced VM harness.

Everything works on image files. The script refuses any path under /dev, so it
never opens a host disk. Partition tables are written with sfdisk, filesystems
are made inside temporary files and copied into their partition, and FAT32
files are written with fat32.py.

  images.py build SCENARIO WORKDIR [--nvme] [--format-root]
  images.py baseline WORKDIR          record the state before the install
  images.py check WORKDIR [--second-boot]
                                     compare the state after the install; --second-boot
                                     also compares the shared ESP with the previous check
  images.py baseline-nvram WORKDIR   update only the recorded NVRAM entries
  images.py check-unchanged WORKDIR  verify that a smoke boot changed no disk
  images.py preflight [TOOL...]      check that the required tools exist
  images.py boot-entry WORKDIR        NVRAM boot entries, one per line
  images.py kernel ISO OUTDIR         extract the ISO kernel and initramfs
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fat32  # noqa: E402

MiB = 1024 ** 2
GiB = 1024 ** 3
SECTOR = 512


def die(msg):
    print(f"images.py: {msg}", file=sys.stderr)
    sys.exit(2)


def check_image_path(path):
    real = os.path.realpath(path)
    if any(p == "/dev" or p.startswith("/dev/") for p in (os.path.abspath(path), real)):
        die(f"refusing to use {path}: only image files are allowed, never devices")
    return path


EXTRA_PATH = "/usr/sbin:/sbin:/usr/local/sbin"


def find_tool(name):
    """Find a host tool. DEMIARCH_VM_TOOLS_ROOT is a directory of tools or an extracted
    distribution root. Tools that are not there come from PATH."""
    root = os.environ.get("DEMIARCH_VM_TOOLS_ROOT")
    if root:
        for subdir in ("", "usr/bin", "usr/sbin", "bin", "sbin"):
            candidate = os.path.join(os.path.abspath(root), subdir, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return shutil.which(name) or shutil.which(name, path=EXTRA_PATH)


def tool(name):
    found = find_tool(name)
    if not found:
        die(f"{name} is missing; install it or put it on PATH, or set "
            "DEMIARCH_VM_TOOLS_ROOT to a directory containing it or to an extracted "
            "distribution root")
    return found


def preflight(extra=()):
    root = os.environ.get("DEMIARCH_VM_TOOLS_ROOT")
    if root and not os.path.isdir(root):
        die(f"DEMIARCH_VM_TOOLS_ROOT is not a directory: {root}")
    missing = False
    for name in ["sfdisk", "sgdisk", "mkfs.fat", "mkfs.ext4", "debugfs", *extra]:
        try:
            tool(name)
        except SystemExit:
            missing = True
    if missing:
        sys.exit(2)


def invoke(args, **kw):
    """Run a tool, using the tools root's own loader and libraries when it has them."""
    args = list(args)
    root = os.environ.get("DEMIARCH_VM_TOOLS_ROOT")
    if root:
        root = os.path.abspath(root)
        if args[0].startswith(root + os.sep):
            with open(args[0], "rb") as f:
                elf = f.read(4) == b"\x7fELF"
            loader = None
            for rel in ("lib/ld-linux-x86-64.so.2", "lib64/ld-linux-x86-64.so.2",
                        "usr/lib/ld-linux-x86-64.so.2"):
                if os.path.isfile(os.path.join(root, rel)):
                    loader = os.path.join(root, rel)
                    break
            libs = [os.path.join(root, d) for d in ("usr/lib", "usr/lib64", "lib", "lib64")
                    if os.path.isdir(os.path.join(root, d))]
            if elf and loader and libs:
                args = [loader, "--library-path", ":".join(libs)] + args
            conf = os.path.join(root, "etc", "mke2fs.conf")
            if os.path.isfile(conf):
                env = dict(os.environ)
                env.setdefault("MKE2FS_CONFIG", conf)
                kw.setdefault("env", env)
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def run(args, **kw):
    res = invoke(args, **kw)
    if res.returncode != 0:
        err = (res.stderr or res.stdout).decode(errors="replace").strip()
        die(f"{' '.join(args)} failed: {err}")
    return res.stdout


def sha_range(path, start, size):
    check_image_path(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(start)
        left = size
        while left:
            b = f.read(min(left, 8 * MiB))
            if not b:
                raise EOFError(f"short read in {path}")
            h.update(b)
            left -= len(b)
    return h.hexdigest()


def sha_file(path):
    return sha_range(path, 0, os.path.getsize(path))


def partitions(path):
    check_image_path(path)
    out = run([tool("sfdisk"), "--json", path])
    table = json.loads(out)["partitiontable"]
    result = []
    for p in table.get("partitions", []):
        node = p["node"]
        num = int("".join(ch for ch in node[len(path):] if ch.isdigit()) or 0)
        result.append({
            "number": num,
            "start": p["start"],
            "size": p["size"],
            "type": p.get("type", "").upper(),
            "name": p.get("name", ""),
            "uuid": p.get("uuid", "").upper(),
        })
    return sorted(result, key=lambda p: p["number"])


def sgdisk_info(path, number):
    return run([tool("sgdisk"), "-i", str(number), path]).decode(errors="replace")


def make_gpt(path, size, parts):
    """parts: list of (number, start_sector, size_sectors, type_code, name)."""
    check_image_path(path)
    with open(path, "wb") as f:
        f.truncate(size)
    lines = ["label: gpt", "unit: sectors", ""]
    for num, start, count, code, name in parts:
        lines.append(f'{num}: start={start}, size={count}, type={code}, name="{name}"')
    script = "\n".join(lines) + "\n"
    if not parts:
        script = "label: gpt\n"
    run([tool("sfdisk"), "--quiet", path], input=script.encode())


def fill_random(path, start, size):
    """Write a small random region at the start and a marker at the end of a partition.
    The middle stays a hole, and whole-partition checksums still cover it."""
    check_image_path(path)
    marker = min(64 * 1024, size)
    head = min(32 * MiB, size - marker)
    with open(path, "r+b") as f:
        for offset, length in ((start, head), (start + size - marker, marker)):
            f.seek(offset)
            left = length
            while left:
                n = min(left, 8 * MiB)
                f.write(os.urandom(n))
                left -= n


def sparse_copy(a, start, size, b, dst_off):
    """Copy a byte range into a new, zeroed destination, skipping zero blocks."""
    a.seek(start)
    pos = 0
    while pos < size:
        chunk = a.read(min(64 * 1024, size - pos))
        if not chunk:
            raise EOFError("short read while copying an image")
        if chunk.count(0) != len(chunk):
            b.seek(dst_off + pos)
            b.write(chunk)
        pos += len(chunk)


def copy_into(src, dst, dst_off):
    check_image_path(src)
    check_image_path(dst)
    with open(src, "rb") as a, open(dst, "r+b") as b:
        sparse_copy(a, 0, os.path.getsize(src), b, dst_off)


def extract_part(disk, part, dst):
    check_image_path(disk)
    check_image_path(dst)
    with open(disk, "rb") as a, open(dst, "wb") as b:
        b.truncate(part["size"] * SECTOR)
        sparse_copy(a, part["start"] * SECTOR, part["size"] * SECTOR, b, 0)


def make_ext4(disk, part, label, files):
    """files: dict of path inside the filesystem -> bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        img = os.path.join(tmp, "fs.img")
        with open(img, "wb") as f:
            f.truncate(part["size"] * SECTOR)
        args = [tool("mkfs.ext4"), "-q", "-F", "-L", label,
                "-E", "lazy_itable_init=1,lazy_journal_init=1,nodiscard"]
        if files:
            src = os.path.join(tmp, "src")
            for rel, data in files.items():
                full = os.path.join(src, rel.lstrip("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "wb") as f:
                    f.write(data)
            args += ["-d", src]
        run(args + [img])
        copy_into(img, disk, part["start"] * SECTOR)


def make_fat_esp(disk, part, files):
    with tempfile.TemporaryDirectory() as tmp:
        img = os.path.join(tmp, "esp.img")
        with open(img, "wb") as f:
            f.truncate(part["size"] * SECTOR)
        run([tool("mkfs.fat"), "-F", "32", "-n", "ESP", img])
        fs = fat32.Fat32(img, 0)
        try:
            for dest, data in files.items():
                src = os.path.join(tmp, "payload")
                with open(src, "wb") as f:
                    f.write(data)
                fs.put(src, dest)
        finally:
            fs.update_fsinfo()
            fs.close()
        copy_into(img, disk, part["start"] * SECTOR)


def part_by_number(path, number):
    for p in partitions(path):
        if p["number"] == number:
            return p
    die(f"partition {number} is missing from {path}")


def sectors(nbytes):
    assert nbytes % SECTOR == 0
    return nbytes // SECTOR


# Scenarios -------------------------------------------------------------------
# Each builder returns a description used by baseline and check:
#   disks: [{id, file, serial, bus, whole_untouched}]
#   parts: [{disk, number, role, untouched}]   role is informational
#   kept_files: [{disk, number, path, sha256}] files that must still exist
#   esp: {disk, number} existing ESP whose files must stay the same, or None
#   plan: plan lines with {disk1}, {disk2} placeholders and partition numbers
#   windows_entry: description of the NVRAM entry to pre-create, or None

def build_multi(work, nvme=False, format_root=False):
    d1 = os.path.join(work, "disk1.img")
    d2 = os.path.join(work, "disk2.img")
    d3 = os.path.join(work, "disk3.img")
    make_gpt(d1, 30 * GiB, [])
    make_gpt(d2, 20 * GiB, [(1, 2048, sectors(4 * GiB), "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "data")])
    make_ext4(d2, part_by_number(d2, 1), "Data",
              {"/proof/keep.bin": os.urandom(8 * MiB),
               "/proof/readme.txt": b"Existing data on disk 2, must stay unchanged.\n"})
    make_gpt(d3, 4 * GiB, [(1, 2048, sectors(4 * GiB) - 2048 - 33, "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "random")])
    p = part_by_number(d3, 1)
    fill_random(d3, p["start"] * SECTOR, p["size"] * SECTOR)
    return {
        "scenario": "multi-nvme" if nvme else "multi",
        "disks": [
            {"id": "disk1", "file": "disk1.img", "serial": "ADVDISK1", "bus": "virtio",
             "whole_untouched": False},
            {"id": "disk2", "file": "disk2.img", "serial": "ADVDISK2",
             "bus": "nvme" if nvme else "virtio", "whole_untouched": False},
            {"id": "disk3", "file": "disk3.img", "serial": "ADVDISK3", "bus": "virtio",
             "whole_untouched": True},
        ],
        "untouched": [["disk2", 1], ["disk3", 1]],
        "formatted": [],
        "kept_files": [["disk2", 1, "/proof/keep.bin"], ["disk2", 1, "/proof/readme.txt"]],
        "esp": None,
        "plan": ["/      {disk1}  rest", "/home  {disk2}  8GiB"],
        "planned_added": {"disk1": ["demiArch ESP", "demiArch root"],
                          "disk2": ["demiArch home"], "disk3": []},
        "windows_entry": None,
    }


def build_dualboot(work, nvme=False, format_root=False, shared=False):
    d1 = os.path.join(work, "disk1.img")
    start = 2048
    esp_sectors = sectors(1024 * MiB) if shared else sectors(260 * MiB)
    msr_sectors = sectors(16 * MiB)
    ntfs_sectors = sectors(6 * GiB)
    linux_bytes = 22 * GiB if format_root else 6 * GiB
    linux_sectors = sectors(linux_bytes)
    layout = []
    for num, count, code, name in [
        (1, esp_sectors, "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "EFI system partition"),
        (2, msr_sectors, "E3C9E316-0B5C-4DB8-817D-F92DF00215AE", "Microsoft reserved partition"),
        (3, ntfs_sectors, "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7", "Basic data partition"),
        (4, linux_sectors, "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "Linux filesystem"),
    ]:
        layout.append((num, start, count, code, name))
        start += count
    make_gpt(d1, 40 * GiB, layout)
    if not shared:
        make_fat_esp(d1, part_by_number(d1, 1), {
            "/EFI/Microsoft/Boot/bootmgfw.efi": os.urandom(64 * 1024),
            "/EFI/Boot/bootx64.efi": os.urandom(48 * 1024),
        })
    if shared:
        # Use fixed contents for the shared-ESP test.
        make_fat_esp(d1, part_by_number(d1, 1), {
            "/EFI/Microsoft/Boot/bootmgfw.efi": b"VM test: Windows Boot Manager" * 128,
            "/EFI/BOOT/BOOTX64.EFI": b"VM test: fallback EFI loader" * 128,
            "/EFI/Microsoft/Boot/BCD": b"VM test: Windows boot configuration",
            "/limine.conf": b"# Another installation's Limine configuration",
            "/amd-ucode.img": b"VM test: existing AMD microcode",
            "/intel-ucode.img": b"VM test: existing Intel microcode",
        })

    # The Microsoft reserved partition stays empty; the new image is already zero there.
    ntfs = part_by_number(d1, 3)
    mkntfs = find_tool("mkfs.ntfs") or find_tool("mkntfs")
    if mkntfs:
        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, "ntfs.img")
            with open(img, "wb") as f:
                f.truncate(ntfs["size"] * SECTOR)
            run([mkntfs, "-F", "-Q", "-L", "Windows", img])
            copy_into(img, d1, ntfs["start"] * SECTOR)
    else:
        fill_random(d1, ntfs["start"] * SECTOR, ntfs["size"] * SECTOR)
    make_ext4(d1, part_by_number(d1, 4), "Linux",
              {"/proof/linux.txt": b"Existing Linux partition.\n"})
    if format_root:
        plan = ["/  {disk1}4  format"]
        untouched = [["disk1", 1], ["disk1", 2], ["disk1", 3]]
        formatted = [["disk1", 4]]
    else:
        plan = ["/  {disk1}  rest"]
        untouched = [["disk1", 1], ["disk1", 2], ["disk1", 3], ["disk1", 4]]
        formatted = []
    if shared:
        plan = ["/  {disk1}  rest", "/boot  {disk1}1  share"]
        # The installer adds files under EFI/demiarch; check the shared ESP by file instead.
        untouched = [part for part in untouched if part != ["disk1", 1]]
    return {
        "scenario": "dualboot-shared" if shared else ("dualboot-format-root" if format_root else "dualboot"),
        "shared_esp": shared,
        "disks": [
            {"id": "disk1", "file": "disk1.img", "serial": "ADVDISK1", "bus": "virtio",
             "whole_untouched": False},
        ],
        "untouched": untouched,
        "formatted": formatted,
        "kept_files": [],
        "esp": ["disk1", 1],
        "plan": plan,
        "planned_added": {"disk1": ["demiArch root"] if shared else ["demiArch ESP"] if format_root
                          else ["demiArch ESP", "demiArch root"]},
        "windows_entry": {"label": "Windows Boot Manager", "disk": "disk1", "number": 1,
                          "loader": "\\EFI\\Microsoft\\Boot\\bootmgfw.efi"},
    }


def build_dualboot_shared(work, nvme=False, format_root=False):
    return build_dualboot(work, nvme=nvme, format_root=format_root, shared=True)


def build_blank(work, nvme=False, format_root=False):
    desc = build_multi(work, nvme=nvme, format_root=format_root)
    path = check_image_path(os.path.join(work, "disk1.img"))
    with open(path, "wb") as f:
        f.truncate(30 * GiB)
    desc["scenario"] = "blank"
    desc["disks"][0]["initially_blank"] = True
    return desc


BUILDERS = {"multi": build_multi, "dualboot": build_dualboot,
            "dualboot-shared": build_dualboot_shared, "blank": build_blank}


# NVRAM -----------------------------------------------------------------------
def _stores(d):
    sig = bytes.fromhex("782cf3aa7b949a43a1802e144ec37792")
    out, pos = [], 0
    while True:
        i = d.find(sig, pos)
        if i < 0:
            return out
        size, = struct.unpack_from("<I", d, i + 16)
        out.append((i, size))
        pos = i + 16


def nvram_boot_entries(path):
    """Return the live Boot#### entries of an OVMF variable store, like efibootmgr."""
    d = open(path, "rb").read()
    latest = {}
    for off, size in _stores(d):
        p, end = off + 28, off + size
        while p + 60 < end:
            startid, state = struct.unpack_from("<HB", d, p)
            if startid != 0x55AA:
                break
            namesz, datasz = struct.unpack_from("<II", d, p + 36)
            name = d[p + 60:p + 60 + namesz].decode("utf-16le", "replace").rstrip("\x00")
            data = d[p + 60 + namesz:p + 60 + namesz + datasz]
            if state == 0x3F:
                latest[name] = data
            else:
                latest.pop(name, None)
            nxt = (p + 60 + namesz + datasz + 3) & ~3
            if nxt <= p:
                break
            p = nxt
    order = []
    if "BootOrder" in latest:
        raw = latest["BootOrder"]
        order = list(struct.unpack(f"<{len(raw) // 2}H", raw))
    entries = []
    for name, data in latest.items():
        if len(name) == 8 and name.startswith("Boot") and all(c in "0123456789ABCDEFabcdef" for c in name[4:]):
            attrs, dpl = struct.unpack_from("<IH", data, 0)
            desc = data[6:].decode("utf-16le", "replace").split("\x00")[0]
            dp = data[6 + 2 * (len(desc) + 1):6 + 2 * (len(desc) + 1) + dpl]
            entries.append((int(name[4:], 16), name, attrs, desc, devpath_text(dp)))
    entries.sort(key=lambda e: (order.index(e[0]) if e[0] in order else 999, e[0]))
    return [f"{n}{'*' if a & 1 else ' '} {desc}\t{dp}" for _, n, a, desc, dp in entries]


def nvram_boot_order(path):
    """Return the actual UEFI BootOrder values, which may reference absent entries."""
    with open(path, "rb") as f:
        d = f.read()
    guid = bytes.fromhex("61dfe48bca93d211aa0d00e098032b8c")
    result = []
    for off, size in _stores(d):
        p, end = off + 28, off + size
        while p + 60 < end:
            startid, state = struct.unpack_from("<HB", d, p)
            if startid != 0x55AA:
                break
            namesz, datasz = struct.unpack_from("<II", d, p + 36)
            name = d[p + 60:p + 60 + namesz].decode("utf-16le", "replace").rstrip("\0")
            data = d[p + 60 + namesz:p + 60 + namesz + datasz]
            if name == "BootOrder" and d[p + 44:p + 60] == guid:
                result = ([f"{n:04X}" for n in struct.unpack(f"<{len(data) // 2}H", data)]
                          if state == 0x3F else [])
            nxt = (p + 60 + namesz + datasz + 3) & ~3
            if nxt <= p:
                break
            p = nxt
    return result


def parse_fat_listing(lines):
    return {path: digest for digest, path in (line.split("  ", 1) for line in (lines or []))}


def devpath_text(dp):
    parts, p = [], 0
    while p + 4 <= len(dp):
        t, s, ln = struct.unpack_from("<BBH", dp, p)
        if ln < 4 or (t == 0x7F and s == 0xFF):
            break
        body = dp[p + 4:p + ln]
        if t == 0x04 and s == 0x01 and len(body) >= 38:
            pn, start, size = struct.unpack_from("<IQQ", body, 0)
            g = body[20:36]  # partition number (4) + start (8) + size (8)
            a, b, c = struct.unpack("<IHH", g[:8])
            guid = f"{a:08x}-{b:04x}-{c:04x}-{g[8:10].hex()}-{g[10:].hex()}"
            parts.append(f"HD({pn},GPT,{guid},{start:#x},{size:#x})")
        elif t == 0x04 and s == 0x04:
            parts.append("File(" + body.decode("utf-16le", "replace").rstrip("\x00") + ")")
        else:
            parts.append(f"Node({t:#x},{s:#x})")
        p += ln
    return "/".join(parts)


# Baseline and checks ---------------------------------------------------------
def load_desc(work):
    with open(os.path.join(work, "scenario.json")) as f:
        return json.load(f)


def disk_path(work, desc, disk_id):
    for d in desc["disks"]:
        if d["id"] == disk_id:
            return check_image_path(os.path.join(work, d["file"]))
    die(f"unknown disk {disk_id}")


def fat_listing(disk, part):
    fs = fat32.Fat32(disk, part["start"] * SECTOR)
    try:
        return [f"{digest or '-'}  {path}" for path, digest in fs.walk()]
    finally:
        fs.f.close()


def ext4_files(disk, part, paths):
    debugfs = tool("debugfs")
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        img = os.path.join(tmp, "fs.img")
        extract_part(disk, part, img)
        for path in paths:
            res = invoke([debugfs, "-R", f"cat {path}", img])
            out[path] = hashlib.sha256(res.stdout).hexdigest() if res.returncode == 0 else None
    return out


def is_zero_disk(path):
    check_image_path(path)
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        first = f.read(MiB)
        f.seek(max(0, size - MiB))
        last = f.read(MiB)
    return not any(first) and not any(last)


def snapshot(work, desc, initial=False):
    snap = {"disks": {}, "parts": {}, "files": {}, "esp": None, "nvram": None}
    for d in desc["disks"]:
        path = disk_path(work, desc, d["id"])
        blank = bool(d.get("initially_blank")) and initial or (
            bool(d.get("initially_blank")) and is_zero_disk(path))
        if blank:
            if not is_zero_disk(path):
                die(f"{d['id']} was expected to be completely blank")
            entries = []
        else:
            entries = partitions(path)
        snap["disks"][d["id"]] = {
            "sha256": sha_file(path) if d["whole_untouched"] else None,
            "entries": {str(p["number"]): p for p in entries},
            "sgdisk": {str(p["number"]): sgdisk_info(path, p["number"]) for p in entries},
        }
    for disk_id, number in desc["untouched"]:
        path = disk_path(work, desc, disk_id)
        p = part_by_number(path, number)
        snap["parts"][f"{disk_id}:{number}"] = sha_range(path, p["start"] * SECTOR, p["size"] * SECTOR)
    for disk_id, number in desc["formatted"]:
        path = disk_path(work, desc, disk_id)
        part = part_by_number(path, number)
        with open(path, "rb") as f:
            f.seek(part["start"] * SECTOR)
            data = f.read(128 * 1024)
        snap.setdefault("formatted", {})[f"{disk_id}:{number}"] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "btrfs": data[65536 + 64:65536 + 72] == b"_BHRfS_M",
        }
    for disk_id, number, fpath in desc["kept_files"]:
        path = disk_path(work, desc, disk_id)
        got = ext4_files(path, part_by_number(path, number), [fpath])
        if got is not None:
            snap["files"][f"{disk_id}:{number}:{fpath}"] = got[fpath]
    if desc["esp"]:
        disk_id, number = desc["esp"]
        path = disk_path(work, desc, disk_id)
        snap["esp"] = fat_listing(path, part_by_number(path, number))
    vars_path = os.path.join(work, "vars.fd")
    if os.path.exists(vars_path):
        snap["nvram"] = nvram_boot_entries(vars_path)
        if desc.get("shared_esp"):
            snap["boot_order"] = nvram_boot_order(vars_path)
    return snap


def cmd_baseline(work):
    desc = load_desc(work)
    snap = snapshot(work, desc, initial=True)
    with open(os.path.join(work, "baseline.json"), "w") as f:
        json.dump(snap, f, indent=2)
    for disk_id, info in snap["disks"].items():
        print(f"baseline {disk_id}: {len(info['entries'])} partitions"
              + (f", whole disk {info['sha256']}" if info["sha256"] else ""))
    for key, digest in snap["parts"].items():
        print(f"baseline partition {key}: {digest}")
    if snap["nvram"] is not None:
        for line in snap["nvram"]:
            print(f"baseline nvram: {line}")


def cmd_check(work, second_boot=False):
    desc = load_desc(work)
    with open(os.path.join(work, "baseline.json")) as f:
        before = json.load(f)
    first_boot = None
    if second_boot:
        with open(os.path.join(work, "after.json")) as f:
            first_boot = parse_fat_listing(json.load(f)["esp"])
    after = snapshot(work, desc)
    with open(os.path.join(work, "after.json"), "w") as f:
        json.dump(after, f, indent=2)
    failures = 0

    def report(ok, text):
        nonlocal failures
        print(("PASS " if ok else "FAIL ") + text)
        if not ok:
            failures += 1

    for d in desc["disks"]:
        disk_id = d["id"]
        b, a = before["disks"][disk_id], after["disks"][disk_id]
        if d["whole_untouched"]:
            report(a["sha256"] == b["sha256"], f"{disk_id} whole disk unchanged ({a['sha256']})")
        for num, entry in b["entries"].items():
            same = a["entries"].get(num) == entry and a["sgdisk"].get(num) == b["sgdisk"].get(num)
            report(same, f"{disk_id} existing partition {num} table entry unchanged")
        if d.get("initially_blank"):
            path = disk_path(work, desc, disk_id)
            table = json.loads(run([tool("sfdisk"), "--json", path]))["partitiontable"]
            report(table.get("label") == "gpt", f"{disk_id} previously blank disk now has a GPT")
        added = sorted(set(a["entries"]) - set(b["entries"]), key=int)
        for num in added:
            e = a["entries"][num]
            print(f"INFO {disk_id} new partition {num}: start {e['start']} size {e['size']} "
                  f"type {e['type']} name '{e['name']}'")
        names = sorted(a["entries"][n]["name"] for n in added)
        expected = sorted(planned_names(desc, disk_id))
        report(names == expected,
               f"{disk_id} only planned partitions added (added {names or 'none'}, planned {expected})")
    for key, digest in before["parts"].items():
        report(after["parts"].get(key) == digest, f"untouched partition {key} byte-identical ({digest})")
    for key, digest in before["files"].items():
        report(after["files"].get(key) == digest and digest is not None,
               f"kept file {key} unchanged ({digest})")
    if before["esp"] is not None and desc.get("shared_esp"):
        old_files = parse_fat_listing(before["esp"])
        new_files = parse_fat_listing(after["esp"])
        report(bool(old_files), "shared ESP baseline contains pre-existing files")
        for name, digest in old_files.items():
            report(name in new_files, f"shared ESP pre-existing entry {name} still exists")
            report(name in new_files and new_files[name] == digest,
                   f"shared ESP pre-existing entry {name} unchanged (sha256 before {digest}, after {new_files.get(name)})")
        for name in ("/EFI/Microsoft/Boot/bootmgfw.efi", "/EFI/BOOT/BOOTX64.EFI"):
            report(name in old_files and old_files[name] != "-", f"shared ESP baseline contains {name}")
        report("/EFI/demiarch/" in new_files, "shared ESP EFI/demiarch exists")
        for name in ("BOOTX64.EFI", "limine.conf", "vmlinuz-linux", "vmlinuz-linux-lts",
                     "initramfs-linux.img", "initramfs-linux-lts.img", "amd-ucode.img", "intel-ucode.img"):
            path = "/EFI/demiarch/" + name
            report(path in new_files and new_files[path] not in ("-", hashlib.sha256(b"").hexdigest()),
                   f"shared ESP contains {path}")
        extra = [name for name in new_files if name not in old_files
                 and name != "/EFI/demiarch/" and not name.startswith("/EFI/demiarch/")]
        report(not extra, f"shared ESP has no new entries outside EFI/demiarch ({sorted(extra)})")
        if first_boot is not None:
            def outside(files):
                return {name: digest for name, digest in files.items()
                        if name != "/EFI/demiarch/" and not name.startswith("/EFI/demiarch/")}
            first_outside, second_outside = outside(first_boot), outside(new_files)
            changed = sorted(name for name in set(first_outside) | set(second_outside)
                             if name not in first_outside or name not in second_outside
                             or first_outside[name] != second_outside[name])
            report(not changed,
                   f"shared ESP unchanged outside EFI/demiarch across both installed boots ({changed})")
        old_order = before.get("boot_order", [])
        new_order = after.get("boot_order", [])
        report(bool(old_order) and all(n in new_order for n in old_order),
               f"BootOrder retains original entries (before {old_order}, after {new_order})")
        current = after.get("nvram") or []
        for line in before.get("nvram") or []:
            report(line in current, f"original firmware boot entry unchanged: {line[:8]}")
    elif before["esp"] is not None:
        report(after["esp"] == before["esp"], "existing ESP files unchanged")
    for key, old in before.get("formatted", {}).items():
        new = after.get("formatted", {}).get(key)
        report(bool(new and new["btrfs"] and old["sha256"] != new["sha256"]),
               f"selected partition {key} was reformatted as Btrfs")
    if desc["windows_entry"]:
        label = desc["windows_entry"]["label"]
        old = [line for line in (before["nvram"] or []) if nvram_label(line) == label]
        current = after["nvram"] or []
        report(bool(old) and all(line in current for line in old),
               f"NVRAM entry '{label}' unchanged before and after the install")
    esps = [e["uuid"].lower() for disk_id, info in after["disks"].items()
            for num, e in info["entries"].items()
            if num not in before["disks"][disk_id]["entries"] and e["name"] == "demiArch ESP"]
    if desc.get("shared_esp"):
        disk_id, number = desc["esp"]
        shared = after["disks"][disk_id]["entries"].get(str(number), {})
        loader = "file(" + chr(92) + "EFI" + chr(92) + "demiarch" + chr(92) + "BOOTX64.EFI)"
        report(bool(shared) and any(
            nvram_label(line) == "Arch Linux Limine Boot Loader"
            and shared["uuid"].lower() in line.lower()
            and loader.lower() in line.lower()
            for line in (after["nvram"] or [])),
            "NVRAM entry for demiArch on the shared ESP exists")
    else:
        report(any(nvram_label(line) == "Arch Linux Limine Boot Loader"
                   and any(uuid in line.lower() for uuid in esps)
                   for line in (after["nvram"] or [])),
               "NVRAM entry for the new demiArch ESP exists")
    return 1 if failures else 0


def nvram_label(line):
    return line[10:].lstrip().split("\t", 1)[0]


def planned_names(desc, disk_id):
    """Partition names the plan adds on a disk, from the scenario description."""
    return desc.get("planned_added", {}).get(disk_id, [])


# ISO kernel ------------------------------------------------------------------
def rock_ridge_name(rec, nlen):
    """Return the Rock Ridge NM name of a directory record, if it has one."""
    su = 33 + nlen
    if su % 2:
        su += 1
    while su + 4 <= len(rec):
        sig = rec[su:su + 2]
        ln = rec[su + 2]
        if ln < 4:
            break
        if sig == b"NM" and ln > 5 and not rec[su + 4] & 0x06:
            return rec[su + 5:su + ln].decode("utf-8", "replace")
        su += ln
    return None


def iso_extract(iso, wanted):
    """Minimal ISO9660 reader: return the bytes of the file at path wanted."""
    check_image_path(iso)
    with open(iso, "rb") as f:
        f.seek(16 * 2048)
        pvd = f.read(2048)
        if pvd[1:6] != b"CD001":
            die(f"{iso} is not an ISO 9660 image")
        root = pvd[156:190]
        extent, size = struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0]
        for comp in [c for c in wanted.strip("/").split("/") if c]:
            f.seek(extent * 2048)
            data = f.read(size)
            found = None
            p = 0
            while p < len(data):
                ln = data[p]
                if ln == 0:
                    p = (p // 2048 + 1) * 2048
                    continue
                rec = data[p:p + ln]
                nlen = rec[32]
                name = rec[33:33 + nlen].decode("ascii", "replace").split(";")[0]
                name = rock_ridge_name(rec, nlen) or name
                if name.upper() == comp.upper():
                    found = rec
                    break
                p += ln
            if found is None:
                die(f"{wanted} is not in {iso}")
            extent = struct.unpack_from("<I", found, 2)[0]
            size = struct.unpack_from("<I", found, 10)[0]
        f.seek(extent * 2048)
        return f.read(size)


def cmd_kernel(iso, outdir):
    os.makedirs(outdir, exist_ok=True)
    for src, dst in [("arch/boot/x86_64/vmlinuz-linux", "vmlinuz-linux"),
                     ("arch/boot/x86_64/initramfs-linux.img", "initramfs-linux.img")]:
        with open(os.path.join(outdir, dst), "wb") as f:
            f.write(iso_extract(iso, src))
    entry = iso_extract(iso, "loader/entries/01-archiso-linux.conf").decode(errors="replace")
    options = ""
    for line in entry.splitlines():
        if line.startswith("options"):
            options = line.split(None, 1)[1].strip()
    with open(os.path.join(outdir, "options"), "w") as f:
        f.write(options + "\n")
    print(options)


def cmd_check_unchanged(work):
    desc = load_desc(work)
    with open(os.path.join(work, "baseline.json")) as f:
        before = json.load(f)
    after = snapshot(work, desc)
    failures = 0
    for section in ("disks", "parts", "files", "esp", "formatted"):
        ok = before.get(section) == after.get(section)
        print(("PASS " if ok else "FAIL ") + f"smoke boot left {section} unchanged")
        failures += 0 if ok else 1
    return 1 if failures else 0


def main(argv):
    if len(argv) < 2 or (len(argv) < 3 and argv[1] != "preflight"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "preflight":
        preflight(argv[2:])
        return 0
    if cmd == "check-unchanged":
        return cmd_check_unchanged(argv[2])
    if cmd == "baseline-nvram":
        work = argv[2]
        path = os.path.join(work, "baseline.json")
        with open(path) as f:
            snap = json.load(f)
        snap["nvram"] = nvram_boot_entries(os.path.join(work, "vars.fd"))
        if load_desc(work).get("shared_esp"):
            snap["boot_order"] = nvram_boot_order(os.path.join(work, "vars.fd"))
        with open(path, "w") as f:
            json.dump(snap, f, indent=2)
        for line in snap["nvram"]:
            print(f"baseline nvram: {line}")
        return 0
    if cmd == "build":
        preflight()
        scenario, work = argv[2], argv[3]
        nvme = "--nvme" in argv[4:]
        format_root = "--format-root" in argv[4:]
        if scenario not in BUILDERS:
            die(f"unknown scenario {scenario}; choose one of {', '.join(BUILDERS)}")
        check_image_path(work)
        os.makedirs(work, exist_ok=True)
        for name in ("disk1.img", "disk2.img", "disk3.img"):
            if os.path.lexists(os.path.join(work, name)):
                die(f"{os.path.join(work, name)} already exists; remove the previous run's images first")
        desc = BUILDERS[scenario](work, nvme=nvme, format_root=format_root)
        with open(os.path.join(work, "scenario.json"), "w") as f:
            json.dump(desc, f, indent=2)
        print(f"built {desc['scenario']} in {work}")
        return 0
    if cmd == "baseline":
        cmd_baseline(argv[2])
        return 0
    if cmd == "check":
        if len(argv) > 3 and argv[3] != "--second-boot":
            die(f"unknown check option {argv[3]}")
        return cmd_check(argv[2], second_boot=len(argv) > 3)
    if cmd == "boot-entry":
        for line in nvram_boot_entries(os.path.join(argv[2], "vars.fd")):
            print(line)
        return 0
    if cmd == "kernel":
        cmd_kernel(argv[2], argv[3])
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
