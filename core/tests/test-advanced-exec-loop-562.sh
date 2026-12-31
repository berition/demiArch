#!/usr/bin/env bash
# Manual loop-device test for the Advanced disk executor (#562).
# Usage: sudo bash core/tests/test-advanced-exec-loop-562.sh
# Only a new temporary image and the loop device attached to it are changed.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin${PATH:+:$PATH}
export LC_ALL=C

skip() { echo "SKIP: Advanced loop-device test: $*"; exit 0; }
(( EUID == 0 )) || skip "requires root"
command -v losetup >/dev/null 2>&1 || skip "losetup is not installed"
losetup --find >/dev/null 2>&1 || skip "losetup cannot allocate a loop device"

self=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")
repo=$(cd "$(dirname "$self")/../.." && pwd)

# Keep /mnt and the simulated UEFI information private to this test.
if [[ ${1:-} != --isolated ]]; then
  command -v unshare >/dev/null 2>&1 || skip "unshare is required for mount isolation"
  unshare --mount --propagation private true >/dev/null 2>&1 \
    || skip "cannot create a private mount namespace"
  exec unshare --mount --propagation private bash "$self" --isolated
fi

for tool in sfdisk mkfs.ext4 mkfs.fat mkfs.btrfs blkid wipefs btrfs lsblk mount umount python3; do
  command -v "$tool" >/dev/null 2>&1 || { echo "error: $tool is required" >&2; exit 1; }
done

while IFS= read -r name; do
  case $name in DEMIARCH_*|WIZ_CONFIRMED|BASH_ENV) unset "$name" ;; esac
done < <(compgen -e)

work=$(mktemp -d /tmp/demiarch-advanced-loop.XXXXXX)
image=$work/disk.img
loop=''
export ADV_LOOP_WORK=$work

cleanup() {
  local rc=$? mp
  trap - EXIT INT TERM HUP
  set +e
  if [[ -z $loop && -f $image ]]; then
    loop=$(losetup -j "$image" -O NAME -n 2>/dev/null | head -n 1)
  fi
  [[ -z $loop ]] || printf '%s\n' "$loop" > "$work/loop"
  # Unmount only mounts made inside this test's private namespace.
  while IFS= read -r mp; do
    [[ -n $mp ]] || continue
    /usr/bin/umount -- "$mp" 2>/dev/null || /usr/bin/umount -l -- "$mp" 2>/dev/null || true
  done < <(python3 - <<'PY'
import os
work = os.environ["ADV_LOOP_WORK"]
loop = ""
try:
    with open(os.path.join(work, "loop")) as f:
        loop = f.read().strip()
except FileNotFoundError:
    pass
mounts = []
with open("/proc/self/mountinfo") as f:
    for line in f:
        left, right = line.split(" - ", 1)
        target = left.split()[4]
        fields = right.split()
        fstype, source = fields[0], fields[1]
        if loop and (source == loop or source.startswith(loop + "p")):
            mounts.append(target)
        elif (target == "/mnt" or target.startswith("/mnt/")) and fstype == "tmpfs" and source == "demiarch-loop-test":
            mounts.append(target)
for target in reversed(mounts):
    print(target)
PY
)
  if [[ $loop =~ ^/dev/loop[0-9]+$ ]]; then
    if [[ $(losetup -n -O BACK-FILE "$loop" 2>/dev/null) == "$image" ]]; then
      sync
      losetup --detach "$loop" || { echo "error: could not detach $loop" >&2; rc=1; }
    fi
    if losetup -j "$image" | grep -q .; then
      echo "error: $image is still attached to a loop device" >&2
      exit 1
    fi
    echo "Cleanup: detached $loop"
    if [[ -f $work/created-nodes ]]; then
      while IFS= read -r mp; do
        case $mp in "$loop"p[0-9]*) [[ ! -b $mp ]] || rm -f -- "$mp" ;; esac
      done < "$work/created-nodes"
    fi
  fi
  rm -f -- "$image"
  rm -rf -- "$work"
  echo "Cleanup: removed $image"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# Host mounts below /mnt are hidden only inside this private namespace.
while IFS= read -r mp; do
  [[ -z $mp ]] || umount -l -- "$mp"
done < <(awk '$5 == "/mnt" || index($5, "/mnt/") == 1 {print $5}' /proc/self/mountinfo | tac)

if [[ ! -r /sys/firmware/efi/fw_platform_size ]] || [[ $(cat /sys/firmware/efi/fw_platform_size) != 64 ]]; then
  [[ -d /sys/firmware ]] || { echo "error: /sys/firmware is missing" >&2; exit 1; }
  mkdir -p "$work/firmware/efi"
  echo 64 > "$work/firmware/efi/fw_platform_size"
  if [[ -d /sys/firmware/efi ]]; then
    mount --bind "$work/firmware/efi" /sys/firmware/efi
  else
    mount --bind "$work/firmware" /sys/firmware
  fi
  echo "Environment: provided 64-bit UEFI information in the private mount namespace."
fi

truncate -s 40G "$image"
printf 'label: gpt\nunit: sectors\n\nstart=2048, size=4194304, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="other OS"\n' \
  | sfdisk --quiet "$image"

loop=$(losetup --partscan --find --show "$image")
printf '%s\n' "$loop" > "$work/loop"
export ADV_LOOP=$loop
[[ $loop =~ ^/dev/loop[0-9]+$ ]] || { echo "error: unexpected device $loop" >&2; exit 1; }
[[ $(losetup -n -O BACK-FILE "$loop") == "$image" ]] || { echo "error: loop device is not backed by the test image" >&2; exit 1; }

mkdir -p "$work/bin" "$work/repo/core" "$work/other"
REAL_TOOLS=$(python3 - <<'PY'
import json, shutil
print(json.dumps({n: shutil.which(n) for n in
 ["lsblk","sfdisk","blkid","wipefs","mkfs.fat","mkfs.btrfs","udevadm","mount","umount","btrfs","mdir"]}))
PY
)
export REAL_TOOLS

cat > "$work/bin/guard" <<'PY'
#!/usr/bin/env python3
import json, os, subprocess, sys, re

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
work = os.environ["ADV_LOOP_WORK"]
loop = os.environ["ADV_LOOP"]
real = json.loads(os.environ["REAL_TOOLS"])

def allowed(p):
    return p == loop or re.fullmatch(re.escape(loop) + r"p[0-9]+", p) is not None

def make_nodes():
    base = os.path.basename(loop)
    sysdir = "/sys/class/block/" + base
    if not os.path.isdir(sysdir):
        return
    for entry in os.listdir(sysdir):
        dev = "/dev/" + entry
        if not re.fullmatch(re.escape(base) + r"p[0-9]+", entry):
            continue
        if not os.path.exists(dev):
            with open(os.path.join(sysdir, entry, "dev")) as f:
                major, minor = map(int, f.read().strip().split(":"))
            os.mknod(dev, 0o60660, os.makedev(major, minor))
            with open(os.path.join(work, "created-nodes"), "a") as f:
                f.write(dev + "\n")

if name == "udevadm":
    if real.get(name):
        subprocess.run([real[name]] + args, check=False)
    make_nodes()
    sys.exit(0)

if name == "lsblk":
    positional = [a for a in args if a.startswith("/dev/")]
    if positional and not all(allowed(p) for p in positional):
        sys.exit(1)
    if "-J" in args:
        p = subprocess.run([real[name]] + args + [loop], text=True, capture_output=True)
        sys.stderr.write(p.stderr)
        if p.returncode:
            sys.stdout.write(p.stdout)
            sys.exit(p.returncode)
        data = json.loads(p.stdout)
        data["blockdevices"] = [d for d in data.get("blockdevices", []) if d.get("path") == loop]
        print(json.dumps(data))
        sys.exit(0)
    if not positional:
        sys.exit(1)

for a in args:
    if a.startswith("/dev/") and not allowed(a):
        print("test refused access to another device: " + a, file=sys.stderr)
        sys.exit(99)

if os.path.exists(os.path.join(work, "simulate-mounts")) and name in ("mount", "btrfs"):
    if name == "btrfs":
        if len(args) == 3 and args[:2] == ["subvolume", "create"] and args[2].startswith("/mnt/"):
            os.mkdir(args[2])
            sys.exit(0)
        sys.exit(99)
    target = args[-1]
    if target != "/mnt" and not target.startswith("/mnt/"):
        sys.exit(99)
    os.makedirs(target, exist_ok=True)
    subprocess.run([real["mount"], "-t", "tmpfs", "demiarch-loop-test", target], check=True)
    sys.exit(0)

os.execv(real[name], [name] + args)
PY
chmod +x "$work/bin/guard"
for tool in lsblk sfdisk blkid wipefs mkfs.fat mkfs.btrfs udevadm btrfs mount; do
  ln -s guard "$work/bin/$tool"
done
if command -v mdir >/dev/null 2>&1; then ln -s guard "$work/bin/mdir"; fi

make_partition_nodes() { "$work/bin/udevadm" settle >/dev/null 2>&1; }
make_partition_nodes
for ((i=0; i<50; i++)); do
  [[ ! -b ${loop}p1 ]] || break
  sleep 0.1
  make_partition_nodes
done
[[ -b ${loop}p1 ]] || { echo "error: the initial loop partition did not appear; this test requires a kernel that scans GPT partitions on loop devices" >&2; exit 1; }

echo "Test image: $image (sparse 40 GiB), attached to $loop"
dd if=/dev/urandom of="${loop}p1" bs=1M count=64 conv=notrunc status=none
mkfs.ext4 -q -F -L other-os "${loop}p1"
mount -t ext4 "${loop}p1" "$work/other"
dd if=/dev/urandom of="$work/other/random-data" bs=1M count=16 status=none
sync -f "$work/other/random-data"
umount "$work/other"
sync

before_hash=$(sha256sum "${loop}p1" | awk '{print $1}')
sfdisk --json "$loop" > "$work/before.json"
echo "Before: other partition sha256 $before_hash"
echo "Before: GPT $(tr -s ' \n' ' ' < "$work/before.json")"

cp -a "$repo/core/lib" "$work/repo/core/lib"
cat > "$work/repo/core/lib/install-system.sh" <<'SH'
install_system_after_mount() {
  ax_planned > "$ADV_LOOP_WORK/planned"
  printf '%s\n' "$ROOT" "$ESP" "$BOOT_DISK" > "$ADV_LOOP_WORK/system"
}
SH
# Hardware detection is unrelated to partitioning and would inspect other disks.
cat >> "$work/repo/core/lib/hardware.sh" <<'SH'
hardware_detect() {
  HW_FIRMWARE='' HW_MICROCODE='' HW_GPU_PACKAGES=()
}
hardware_choose_gpu_packages() { HW_GPU_PACKAGES=(); }
SH

supported=1
for fs in btrfs vfat; do
  if ! awk -v fs="$fs" '$NF == fs {found=1} END {exit !found}' /proc/filesystems; then
    modprobe "$fs" >/dev/null 2>&1 || true
  fi
  if ! awk -v fs="$fs" '$NF == fs {found=1} END {exit !found}' /proc/filesystems; then
    supported=0
  fi
done
if (( ! supported )); then
  touch "$work/simulate-mounts"
  echo "NOTE: this kernel cannot mount Btrfs and/or FAT. Partitioning and formatting are real; mounting and subvolume creation are simulated."
fi

printf '/ %s 25GiB\n/boot %s 1GiB\n' "$loop" "$loop" > "$work/plan"
printf 'understood\n%s\n' "$loop" > "$work/answers"

rc=0
PATH="$work/bin:$PATH" \
  DEMIARCH_ADVANCED_TEST=demiarch-advanced-loop-or-mock-test \
  DEMIARCH_ADVANCED_LOG="$work/install.log" \
  DEMIARCH_USER=alex DEMIARCH_PASSWORD=test-password DEMIARCH_PROFILE=minimal \
  DEMIARCH_SKIP_APPS='' \
  bash -c 'source "$1/core/lib/advanced-disks.sh"; advanced_disk_main --advanced --plan "$2"' \
  _ "$work/repo" "$work/plan" < "$work/answers" || rc=$?
sync
make_partition_nodes

after_hash=$(sha256sum "${loop}p1" | awk '{print $1}')
sfdisk --json "$loop" > "$work/after.json"
echo "After: other partition sha256 $after_hash"
echo "After: GPT $(tr -s ' \n' ' ' < "$work/after.json")"

if (( rc != 0 )); then
  echo "error: executor exited with status $rc" >&2
  [[ ! -f $work/install.log ]] || cat "$work/install.log" >&2
  exit "$rc"
fi

python3 - "$work" "$loop" "$before_hash" "$after_hash" <<'PY'
import json, os, subprocess, sys
work, loop, before_hash, after_hash = sys.argv[1:]

def load(name):
    with open(os.path.join(work, name)) as f:
        return json.load(f)

before = load("before.json")["partitiontable"]
after = load("after.json")["partitiontable"]
assert before_hash == after_hash, "the other partition's bytes changed"
assert after["label"] == "gpt" and after.get("id") == before.get("id"), "GPT identity changed"
old = before["partitions"]
new = after["partitions"]
assert len(old) == 1
assert len(new) == 3, f"expected exactly three partitions, got {new}"
current = next((p for p in new if p["node"] == old[0]["node"]), None)
assert current is not None, "the other partition is missing"
for key in ("start", "size", "type", "uuid"):
    assert current.get(key) == old[0].get(key), f"other partition {key} changed: {current} != {old[0]}"

with open(os.path.join(work, "planned")) as f:
    planned = [line.split() for line in f if line.strip()]
with open(os.path.join(work, "system")) as f:
    system = f.read().splitlines()
assert system == [loop + "p3", loop + "p2", loop], system
assert len(planned) == 2, planned
added = [p for p in new if p["node"] != old[0]["node"]]
expected = {
    "/boot": (loop + "p2", "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "vfat"),
    "/": (loop + "p3", "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "btrfs"),
}
sector = after.get("sectorsize", 512)

def fs(dev):
    return subprocess.check_output(["blkid", "-p", "-s", "TYPE", "-o", "value", dev], text=True).strip()

assert fs(loop + "p1") == "ext4"
seen = set()
for mount, disk, number, part, start, end in planned:
    dev, typ, kind = expected[mount]
    assert disk == loop and part == dev
    p = next(p for p in added if p["node"] == dev)
    assert p["start"] == int(start) and p["start"] + p["size"] == int(end), (p, start, end)
    assert p["type"].upper() == typ, p
    assert fs(dev) == kind, (dev, fs(dev))
    if mount == "/boot":
        assert p["size"] * sector == 1024**3
    else:
        assert p["size"] * sector == 25 * 1024**3
    assert p["start"] >= old[0]["start"] + old[0]["size"]
    seen.add(dev)
    print(f"Added: {dev} {mount} type={p['type']} start={p['start']} size={p['size']} filesystem={kind}")
assert seen == {p["node"] for p in added}
ranges = sorted((p["start"], p["start"] + p["size"]) for p in new)
for a, b in zip(ranges, ranges[1:]):
    assert a[1] <= b[0], "partitions overlap"
print("PASS: other partition bytes and GPT entry are unchanged; only the planned ESP and root were added.")
PY
