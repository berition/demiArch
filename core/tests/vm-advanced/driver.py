#!/usr/bin/env python3
"""Drive the Advanced installer in QEMU. Only disk image files are attached."""
import argparse
import fcntl
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
import images  # noqa: E402

SCENARIOS = {
    "multi": ("multi", []),
    "multi-nvme": ("multi", ["--nvme"]),
    "blank": ("blank", []),
    "dualboot": ("dualboot", []),
    "dualboot-format-root": ("dualboot", ["--format-root"]),
    "dualboot-shared": ("dualboot-shared", []),
}
MARKER = ".demiarch-vm-advanced"
ACTIVE = os.path.join("/tmp", f"demiarch-vm-advanced-{os.getuid()}.lock")
DISK_FILES = ["disk1.img", "disk2.img", "disk3.img", "vars.fd", "boot", "control"]
OWNED = DISK_FILES + [
    "scenario.json", "baseline.json", "after.json", "plan", "status.json", "run.log",
    "serial-nvram.log", "serial-live.log", "serial-installed.log", "serial-installed-first.log", "qemu.log",
]
OVMF = [
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd"),
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
]
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
                  r"|\x1b[()][A-Z0-9]|\x1b[=>]")
LIMINE = "Arch Linux Limine Boot Loader"
REDACTED = b"[redacted]"
# Readiness probe must stay quote-free so partial serial loss during login/PAM
# can never leave the guest shell stuck at a PS2 continuation prompt ('>').
LOGIN_READY_PROBE = r"echo; echo VM\READY"
LOGIN_EXEC_BASH = "exec env PS1='vmsh> ' TERM=dumb bash --noprofile --norc -i"
LOGIN_BASH_PROBE = "stty -echo; printf '\\nVM%sBASH %s\\n' '' \"$BASH_VERSION\""
LOGIN_QUIET_DMESG = "dmesg -n 1 2>/dev/null || true"
MOUNT_SHARES_SCRIPT = (
    "mkdir -p /repo /vmcontrol; "
    "mount -t 9p -o trans=virtio,version=9p2000.L,ro hostshare /repo; "
    "mount -t 9p -o trans=virtio,version=9p2000.L,ro vmcontrol /vmcontrol; "
    "test -f /repo/core/install.sh"
)
PREPARE_INSTALL_SCRIPT = r"""if ! { pacman-key --init && pacman-key --populate archlinux; } >/root/key.log 2>&1; then
  tail -n 40 /root/key.log >&2
  exit 1
fi
mkdir -p /root/demiarch
tar -C /repo --exclude=.git --exclude=__pycache__ -cf - . | tar -C /root/demiarch -xf -
"""
HOME_OWNER_SCRIPT = "findmnt -n /home >/dev/null; stat -c '%U' /home/testuser"


class Failure(Exception):
    pass


def safe(path):
    for p in (os.path.abspath(path), os.path.realpath(path)):
        if p == "/dev" or p.startswith("/dev/"):
            raise Failure(f"refusing to use {path}: only image files are allowed, never devices")
    return os.path.realpath(path)


def regular(path):
    real = safe(path)
    try:
        mode = os.stat(real).st_mode
    except OSError as e:
        raise Failure(f"cannot read {path}: {e.strerror}") from e
    if not stat.S_ISREG(mode):
        raise Failure(f"{path} is not a regular file")
    return real


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def remove(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def disk_files_exist(work):
    return [n for n in ("disk1.img", "disk2.img", "disk3.img")
            if os.path.lexists(os.path.join(work, n))]


def q(value):
    # QEMU option syntax uses doubled commas for a literal comma.
    return str(value).replace(",", ",,")


def part_name(dev, number):
    return f"{dev}p{number}" if dev[-1].isdigit() else f"{dev}{number}"


def firmware():
    code = os.environ.get("DEMIARCH_OVMF_CODE")
    variables = os.environ.get("DEMIARCH_OVMF_VARS")
    if not code or not variables:
        for c, v in OVMF:
            if os.path.isfile(c) and os.path.isfile(v):
                code, variables = code or c, variables or v
                break
    if not code or not variables:
        raise Failure("OVMF is missing; install edk2-ovmf or set DEMIARCH_OVMF_CODE and DEMIARCH_OVMF_VARS")
    return regular(code), regular(variables)


class Scrubber:
    """Replace secrets in a byte stream, even when one is split across writes."""

    def __init__(self, secrets):
        self.secrets = secrets
        self.pending = b""

    def feed(self, data, final=False):
        buf = self.pending + data
        self.pending = b""
        secrets = [s.encode() if isinstance(s, str) else s for s in self.secrets if s]
        if not secrets:
            return buf
        out = bytearray()
        i = 0
        while i < len(buf):
            hit = next((s for s in secrets if buf.startswith(s, i)), None)
            if hit:
                out += REDACTED
                i += len(hit)
                continue
            rest = buf[i:]
            if not final and any(s.startswith(rest) for s in secrets):
                # The rest may be the start of a secret that continues in the next write.
                self.pending = rest
                break
            out.append(buf[i])
            i += 1
        return bytes(out)


class Run:
    def __init__(self, args, work):
        self.args = args
        self.work = work
        self.vm = None
        self.failures = 0
        self.secrets = []
        self.log = open(os.path.join(work, "run.log"), "a", buffering=1)

    def scrub(self, text):
        for secret in self.secrets:
            text = text.replace(secret, REDACTED.decode())
        return text

    def say(self, text):
        text = self.scrub(text)
        print(text, flush=True)
        self.log.write(text + "\n")

    def stage(self, name):
        self.say(f"INFO {name}")
        write(os.path.join(self.work, "status.json"), self.scrub(json.dumps({
            "scenario": self.args.scenario, "state": name, "pid": os.getpid(),
            "qemu_pid": self.vm.proc.pid if self.vm and self.vm.proc.poll() is None else None,
        }, indent=2) + "\n"))

    def result(self, ok, text):
        self.say(("PASS " if ok else "FAIL ") + text)
        if not ok:
            self.failures += 1
            raise Failure(text)

    def images(self, *args):
        cmd = [sys.executable, "-B", os.path.join(HERE, "images.py"), *args]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout.splitlines():
            self.say(line)
            if line.startswith("FAIL "):
                self.failures += 1
        if p.returncode:
            raise Failure(f"images.py {args[0]} exited with {p.returncode}")
        return p.stdout

    def sizes(self):
        for name in disk_files_exist(self.work):
            st = os.stat(os.path.join(self.work, name))
            self.say(f"INFO {name}: {st.st_blocks * 512 / images.MiB:.1f} MiB allocated, "
                     f"{st.st_size / images.GiB:.1f} GiB apparent")


class VM:
    def __init__(self, run, mode, desc, fw):
        self.run = run
        self.work = run.work
        self.mode = mode
        self.buffer = bytearray()
        self.cursor = 0
        self.lock = threading.Lock()
        self.counter = 0
        self.closed = False
        self.mounted = False
        accel = os.environ.get("DEMIARCH_VM_ACCEL", "tcg")
        cmd = [images.tool("qemu-system-x86_64"), "-accel", accel, "-machine", "q35",
               "-cpu", "max" if accel == "tcg" else "host", "-smp", "4", "-m", "4096",
               "-drive", f"if=pflash,format=raw,readonly=on,file={q(fw[0])}",
               "-drive", f"if=pflash,format=raw,file={q(regular(os.path.join(self.work, 'vars.fd')))}",
               "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
               "-serial", "stdio", "-monitor", "none", "-display", "none", "-vga", "std",
               "-no-reboot"]
        # Reverse the attachment order to show that the tests do not rely on disk names.
        for d in reversed(desc["disks"]):
            path = regular(images.disk_path(self.work, desc, d["id"]))
            device = "nvme" if d["bus"] == "nvme" else "virtio-blk-pci"
            cmd += ["-drive", f"if=none,id={d['id']},file={q(path)},format=raw",
                    "-device", f"{device},drive={d['id']},serial={d['serial']}"]
        if mode != "installed":
            boot = os.path.join(self.work, "boot")
            with open(os.path.join(boot, "options")) as f:
                options = f.read().strip()
            if not options:
                raise Failure("the ISO has no archiso boot options")
            cmd += [
                "-kernel", regular(os.path.join(boot, "vmlinuz-linux")),
                "-initrd", regular(os.path.join(boot, "initramfs-linux.img")),
                "-append", options + " console=tty0 console=ttyS0,115200 demiarch.shell",
                "-drive", f"file={q(run.args.iso)},media=cdrom,readonly=on",
                "-virtfs", f"local,path={q(REPO)},mount_tag=hostshare,security_model=none,readonly=on",
                "-virtfs", f"local,path={q(os.path.join(self.work, 'control'))},"
                           "mount_tag=vmcontrol,security_model=none,readonly=on",
            ]
        self.serial = open(os.path.join(self.work, f"serial-{mode}.log"), "wb", buffering=0)
        self.scrubber = Scrubber(run.secrets)
        self.qemu_log = open(os.path.join(self.work, "qemu.log"), "ab", buffering=0)
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=self.qemu_log, start_new_session=True)
        except OSError:
            self.serial.close()
            self.qemu_log.close()
            raise
        self.reader = threading.Thread(target=self.read_loop, daemon=True)
        self.reader.start()

    def read_loop(self):
        while True:
            data = os.read(self.proc.stdout.fileno(), 65536)
            if not data:
                break
            self.serial.write(self.scrubber.feed(data))
            with self.lock:
                self.buffer.extend(data)

    def text(self):
        with self.lock:
            data = bytes(self.buffer)
        return ANSI.sub("", data.decode("utf-8", "replace")).replace("\r", "")

    def tail(self):
        return "\n".join(self.text()[-3000:].splitlines()[-30:])

    def send(self, line):
        self.proc.stdin.write((line + "\r").encode())
        self.proc.stdin.flush()

    def send_ctrl_c(self):
        self.proc.stdin.write(b"\x03\r")
        self.proc.stdin.flush()

    def check_alive(self):
        if self.proc.poll() is not None:
            time.sleep(0.2)
            raise Failure(f"QEMU exited during {self.mode} (status {self.proc.returncode})\n{self.tail()}")
        if shutil.disk_usage(self.work).free < 2 * images.GiB:
            raise Failure("less than 2 GiB of free disk space remains; stopping the VM")

    def expect(self, pattern, timeout, start=None):
        rx = re.compile(pattern, re.M)
        deadline = time.monotonic() + timeout
        offset = self.cursor if start is None else start
        while True:
            m = rx.search(self.text(), offset)
            if m:
                self.cursor = m.end()
                return m
            self.check_alive()
            if time.monotonic() >= deadline:
                raise Failure(f"timed out after {timeout}s waiting for {pattern!r} ({self.mode})\n{self.tail()}")
            time.sleep(0.3)

    def login(self, password=None):
        self.expect(r"login: *", 600)
        self.send("root")
        if password is not None:
            self.expect(r"[Pp]assword: *", 120)
            self.send(password)
        time.sleep(0.5)
        deadline = time.monotonic() + 120
        attempt = 0
        while True:
            if attempt > 0:
                self.send_ctrl_c()
                time.sleep(0.2)
            attempt += 1
            start = len(self.text())
            self.send(LOGIN_READY_PROBE)
            try:
                self.expect(r"^VMREADY$", 10, start=start)
                break
            except Failure:
                self.check_alive()
                if time.monotonic() > deadline:
                    raise
        self.send(LOGIN_EXEC_BASH)
        time.sleep(1)
        start = len(self.text())
        self.send(LOGIN_BASH_PROBE)
        self.expect(r"^VMBASH [0-9].*$", 60, start=start)
        self.send(LOGIN_QUIET_DMESG)

    def command(self, script, timeout=300):
        """Run a bash script in the guest and return its output."""
        self.counter += 1
        n = self.counter
        if self.mode != "installed" and self.mounted:
            name = f"command-{self.mode}-{n}.sh"
            write(os.path.join(self.work, "control", name),
                  "#!/bin/bash\nset -euo pipefail\n" + script + "\n")
            command = f"bash /vmcontrol/{name}"
        else:
            # Installed systems have no shared directory; only single-line commands go there.
            command = format_inline_command(script)
        if len(command.encode()) > 3500:
            raise Failure("serial command is too long")
        start = len(self.text())
        self.send(wrap_serial_command(command, n))
        m = self.expect(rf"^VMDONE {n} ([0-9]+)$", timeout, start=start)
        out = self.text()[start:m.start()]
        if int(m.group(1)) != 0:
            raise Failure(f"guest command {n} failed with {m.group(1)}:\n{out[-3000:]}")
        return out

    def mount_shares(self):
        self.command(MOUNT_SHARES_SCRIPT)
        self.mounted = True

    def resolve(self, desc):
        out = self.command(build_resolve_script(desc), 180)
        found = {}
        for d in desc["disks"]:
            ms = re.findall(rf"^VMDISK {d['id']} {d['serial']} {d['bus']} (/dev/[A-Za-z0-9]+)$", out, re.M)
            self.run.result(len(ms) == 1,
                            f"{d['id']} ({d['bus']}, serial {d['serial']}) resolved to "
                            + (ms[0] if ms else "nothing"))
            found[d["id"]] = ms[0]
        self.run.result(len(set(found.values())) == len(found), "resolved disks are distinct")
        return found

    def poweroff(self):
        self.send("sync; poweroff")
        try:
            self.proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            self.stop()
            raise Failure(f"guest did not power off ({self.mode})")
        rc = self.proc.returncode
        self.stop()
        if rc != 0:
            raise Failure(f"QEMU exited with {rc} after poweroff ({self.mode})")

    def stop(self):
        if self.closed:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.reader.join(timeout=5)
        try:
            self.serial.write(self.scrubber.feed(b"", final=True))
        except OSError:
            pass
        for f in (self.proc.stdin, self.proc.stdout, self.serial, self.qemu_log):
            try:
                f.close()
            except OSError:
                pass
        self.closed = True


def format_inline_command(script):
    return "bash -c " + shlex.quote("set -eu -o pipefail; " + script.replace("\n", "; "))


def wrap_serial_command(command, n):
    return f"{command}; vmrc=$?; printf '\\nVM%sDONE {n} %s\\n' '' \"$vmrc\""


def build_resolve_script(desc):
    lines = ["udevadm settle --timeout=30 || true", r"""resolve_disk() {
  local id=$1 serial=$2 bus=$3 link name dev actual i
  local -a matches
  for i in $(seq 1 30); do
    matches=()
    for link in /dev/disk/by-id/*; do
      [[ -e $link ]] || continue
      name=${link##*/}
      case $bus in
        virtio) [[ $name == "virtio-$serial" ]] || continue ;;
        nvme)
          [[ $name == nvme-*"_$serial" || $name == nvme-*"_${serial}_1" ||
             $name == nvme-*"_${serial}-ns1" ]] || continue ;;
        *) return 1 ;;
      esac
      dev=$(readlink -f "$link")
      [[ -b $dev && ! -e /sys/class/block/${dev#/dev/}/partition ]] || continue
      actual=$(lsblk -dn -o SERIAL "$dev" | xargs)
      if [[ $actual != "$serial" ]]; then
        echo "serial mismatch: $link -> $dev has '$actual', expected '$serial'" >&2
        return 1
      fi
      [[ " ${matches[*]} " == *" $dev "* ]] || matches+=("$dev")
    done
    if (( ${#matches[@]} == 1 )); then
      printf 'VMDISK %s %s %s %s\n' "$id" "$serial" "$bus" "${matches[0]}"
      return 0
    fi
    if (( ${#matches[@]} > 1 )); then
      echo "more than one disk has serial $serial" >&2
      return 1
    fi
    sleep 1
  done
  echo "could not find disk with serial $serial in /dev/disk/by-id" >&2
  ls -l /dev/disk/by-id >&2 || true
  return 1
}"""]
    for d in desc["disks"]:
        lines.append("resolve_disk " + " ".join(shlex.quote(d[k]) for k in ("id", "serial", "bus")))
    return "\n".join(lines)


def build_install_script(password):
    return r"""#!/bin/bash
unset DEMIARCH_YES DEMIARCH_DRY_RUN WIZ_CONFIRMED DEMIARCH_ADVANCED_TEST DEMIARCH_SYSROOT
export DEMIARCH_USER=testuser DEMIARCH_HOSTNAME=demiarch DEMIARCH_PROFILE=minimal
""" + "export DEMIARCH_PASSWORD=" + shlex.quote(password) + r"""
bash /root/demiarch/core/install.sh --advanced --plan /vmcontrol/plan
rc=$?
printf '\nVM%sINSTALL %s\n' '' "$rc"
"""


def build_fstab_script(desc):
    plan = {line.split()[0]: line.split()[1] for line in desc["plan"]}
    targets = ["/"] + [m for m in ("/home", "swap") if m in plan]
    script = [r"""printf '\nVM%sFSTAB begin\n' ''""", "cat /etc/fstab",
              r"""printf '\nVM%sFSTAB end\n' ''"""]
    for m in targets:
        if m == "swap":
            script.append(r"""for dev in $(swapon --noheadings --show=NAME); do printf '\nVM%sMOUNT swap %s\n' '' "$(blkid -s UUID -o value "$dev" || true)"; done""")
        else:
            script.append(rf"""printf '\nVM%sMOUNT {m} %s\n' '' "$(findmnt -no UUID --mountpoint {m} || true)" """)
    return "\n".join(script)


def build_preserved_check_command(part, path):
    return (f"mkdir -p /mnt/preserved; "
            f"mount -o ro {shlex.quote(part)} /mnt/preserved; "
            f"sha256sum /mnt/preserved{shlex.quote(path)}; "
            f"umount /mnt/preserved")


def render_plan(run, desc, disks):
    def replace(m):
        dev = disks[m.group(1)]
        return part_name(dev, int(m.group(2))) if m.group(2) else dev
    plan = "\n".join(re.sub(r"\{(disk\d+)\}(\d*)", replace, line) for line in desc["plan"]) + "\n"
    write(os.path.join(run.work, "plan"), plan)
    write(os.path.join(run.work, "control", "plan"), plan)
    return plan


def expected_prompts(run, desc, disks):
    mount_order = {"/boot": 0, "/": 1, "/home": 2, "swap": 3}
    targets = []
    for line in sorted(desc["plan"], key=lambda x: mount_order[x.split()[0]]):
        disk = disks[re.match(r"\{(disk\d+)\}", line.split()[1]).group(1)]
        if disk not in targets:
            targets.append(disk)
    prompts = []
    for disk in targets:
        prompts.append({"kind": "disk", "answer": disk,
                        "pattern": rf"Type +{re.escape(disk)} +to add demiArch to this disk: *"})
    for disk_id, number in desc["formatted"]:
        part = part_name(disks[disk_id], number)
        p = images.part_by_number(images.disk_path(run.work, desc, disk_id), number)
        size = p["size"] * images.SECTOR
        summary = (f"{part} ({size // images.GiB}.{(size % images.GiB) * 10 // images.GiB} GiB, "
                   "ext4, label 'Linux') WILL BE ERASED")
        prompts.append({"kind": "erase", "answer": part, "summary": summary,
                        "pattern": rf"Type +{re.escape(part)} +to erase this existing partition: *"})
    return prompts


def install(run, vm, desc, disks, password):
    plan = render_plan(run, desc, disks)
    run.say("INFO plan:\n" + plan.rstrip())
    prompts = expected_prompts(run, desc, disks)
    script = build_install_script(password)
    write(os.path.join(run.work, "control", "install.sh"), script)
    cursor = len(vm.text())
    idx = 0
    acknowledged = False
    timeout = int(os.environ.get("DEMIARCH_VM_INSTALL_TIMEOUT", "3600"))
    deadline = time.monotonic() + timeout
    vm.send("bash /vmcontrol/install.sh")
    while True:
        text = vm.text()[cursor:]
        m = re.search(r"^VMINSTALL ([0-9]+)$", text, re.M)
        if m:
            rc = int(m.group(1))
            vm.cursor = cursor + m.end()
            run.result(rc == 0 and idx == len(prompts),
                       f"Advanced install exited with {rc}; {idx}/{len(prompts)} disk confirmations answered")
            return
        m = re.search(r"Type +[^\n]*?: +", text)
        if m:
            prompt = m.group(0)
            if not acknowledged and idx == 0 and re.match(r"Type +understood +to continue: *", prompt):
                answer = "understood"
                acknowledged = True
            elif idx < len(prompts) and re.match(prompts[idx]["pattern"], prompt):
                p = prompts[idx]
                if p["kind"] == "erase" and p["summary"] not in text[:m.start()]:
                    vm.send("")
                    raise Failure(f"erase confirmation did not name the expected partition: {p['summary']}")
                answer = p["answer"]
                idx += 1
            else:
                vm.send("")
                raise Failure(f"unexpected installer prompt: {prompt.strip()}")
            time.sleep(0.5)
            vm.send(answer)
            run.say(f"INFO answered confirmation: {answer}")
            cursor += m.end()
            continue
        vm.check_alive()
        if time.monotonic() > deadline:
            raise Failure(f"installation timed out after {timeout}s\n{vm.tail()}")
        time.sleep(0.5)


def enable_serial(desc, disks, password):
    lines = ["disk=" + shlex.quote(disks["disk1"]), r"""label_part() {
  local p real found=''
  for p in /dev/disk/by-partlabel/*; do
    [[ -e $p ]] || continue
    real=$(readlink -f "$p")
    if [[ $(lsblk -dno PARTLABEL "$real") == "$1" &&
          /dev/$(lsblk -dno PKNAME "$real") == "$disk" ]]; then
      [[ -z $found ]] || { echo "duplicate partition label: $1" >&2; return 1; }
      found=$real
    fi
  done
  [[ -n $found ]] || { echo "installed partition '$1' not found on $disk" >&2; return 1; }
  printf '%s\n' "$found"
}"""]
    if desc["formatted"]:
        disk_id, number = desc["formatted"][0]
        lines.append("root=" + shlex.quote(part_name(disks[disk_id], number)))
    else:
        lines.append("root=$(label_part 'demiArch root')")
    if desc.get("shared_esp"):
        disk_id, number = desc["esp"]
        esp_line = "esp=" + shlex.quote(part_name(disks[disk_id], number))
        config = "/mnt/boot/EFI/demiarch/limine.conf"
    else:
        esp_line = "esp=$(label_part 'demiArch ESP')"
        config = "/mnt/boot/limine.conf"
    lines += [
        esp_line,
        'mount -o subvol=@ "$root" /mnt',
        'mount "$esp" /mnt/boot',
        f"""sed -i -e '/^[[:space:]]*cmdline:/ s|$| console=tty0 console=ttyS0,115200|' -e 's/^timeout:.*/timeout: 1/' {config}""",
        f"[[ $(grep -c 'console=ttyS0' {config}) == 3 ]]",
        "mkdir -p /mnt/etc/systemd/system/getty.target.wants",
        "ln -sf /usr/lib/systemd/system/serial-getty@.service "
        "/mnt/etc/systemd/system/getty.target.wants/serial-getty@ttyS0.service",
        "printf 'root:%s\\n' " + shlex.quote(password) + " | arch-chroot /mnt chpasswd",
        "sync",
        "umount -R /mnt",
    ]
    return "\n".join(lines)


def log_efi(run, out):
    entries = {}
    for line in out.splitlines():
        m = re.match(r"^(Boot[0-9A-Fa-f]{4})\*?\s+(.*)$", line.strip())
        if m:
            entries[m.group(1)] = m.group(2)
    for num, entry in entries.items():
        run.say(f"INFO guest nvram: {num} {entry}")
    return entries


def stop_vm(run):
    if run.vm:
        run.vm.stop()
        run.vm = None


def check_fstab(run, vm, desc):
    plan = {line.split()[0]: line.split()[1] for line in desc["plan"]}
    targets = ["/"] + [m for m in ("/home", "swap") if m in plan]
    out = vm.command(build_fstab_script(desc))
    match = re.search(r"^VMFSTAB begin\n(.*)\nVMFSTAB end$", out, re.M | re.S)
    if match is None:
        run.result(False, "installed system: could not read /etc/fstab")
    run.say("INFO /etc/fstab:\n" + match.group(1).rstrip("\n"))
    entries = [line.split() for line in match.group(1).splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    names = {"/": "demiArch root", "/home": "demiArch home", "swap": "demiArch swap"}
    for m in targets:
        target = re.fullmatch(r"\{(disk\d+)\}(\d*)", plan.get(m, ""))
        if target is None:
            run.result(False, f"installed system: plan does not name the partition for {m}")
        disk_id, number = target.groups()
        disk = images.disk_path(run.work, desc, disk_id)
        parts = [p for p in images.partitions(disk)
                 if (p["number"] == int(number) if number else p["name"] == names[m])]
        uuid = ""
        if len(parts) == 1:
            p = parts[0]
            probe = images.invoke([images.tool("blkid"), "-p", "-O", str(p["start"] * images.SECTOR),
                                   "-S", str(p["size"] * images.SECTOR), "-s", "UUID", "-o", "value", disk])
            if probe.returncode == 0:
                uuid = probe.stdout.decode().strip()
        found = [e for e in entries if len(e) >= 3 and
                 (e[2] == "swap" if m == "swap" else e[1] == m)]
        mounted = re.findall(rf"^VMMOUNT {re.escape(m)} (\S+)$", out, re.M)
        if m == "swap":
            configured = any(e[0] == f"UUID={uuid}" for e in found)
        else:
            configured = len(found) == 1 and found[0][0] == f"UUID={uuid}"
        where = f"{disk_id} partition {parts[0]['number']}" if len(parts) == 1 else f"{disk_id} (no unique partition)"
        run.result(bool(uuid) and configured and mounted.count(uuid) == 1,
                   f"installed system: {m} uses UUID={uuid or 'unknown'} in /etc/fstab, "
                   f"matching {where} (fstab: {', '.join(e[0] for e in found) or 'none'}; "
                   f"active: {', '.join(mounted) or 'none'})")


def shared_guest_snapshot(vm, desc, disks):
    """Read the shared ESP read-only and record file hashes and firmware order."""
    disk_id, number = desc["esp"]
    part = shlex.quote(part_name(disks[disk_id], number))
    command = f"""mkdir -p /mnt/shared-check
mount -o ro {part} /mnt/shared-check
printf '\nVM%sSHARED begin\n' ''
find /mnt/shared-check -type d -printf 'D %p\n' | LC_ALL=C sort
find /mnt/shared-check -type f -exec sha256sum {{}} + | LC_ALL=C sort
efibootmgr
umount /mnt/shared-check
printf '\nVM%sSHARED end\n' ''
""" 
    out = vm.command(command, 300)
    m = re.search(r"^VMSHARED begin\n(.*?)^VMSHARED end$", out, re.M | re.S)
    if m is None:
        raise Failure("could not read the shared ESP")
    files, directories, order = {}, [], []
    for line in m.group(1).splitlines():
        if line.startswith("D /mnt/shared-check"):
            directories.append(line[len("D /mnt/shared-check"):] or "/")
        h = re.fullmatch(r"([0-9a-f]{64})  /mnt/shared-check(/.*)", line)
        if h:
            files[h.group(2)] = h.group(1)
        if line.startswith("BootOrder:"):
            order = [n.strip().upper() for n in line.split(":", 1)[1].split(",") if n.strip()]
    return {"files": files, "directories": directories, "order": order}


def workflow(run, fw):
    a, work = run.args, run.work
    run.stage("building images")
    shutil.copyfile(fw[1], os.path.join(work, "vars.fd"))
    os.makedirs(os.path.join(work, "control"), mode=0o700)
    scenario, flags = SCENARIOS[a.scenario]
    run.images("build", scenario, work, *flags)
    run.sizes()
    desc = images.load_desc(work)
    run.images("kernel", a.iso, os.path.join(work, "boot"))
    run.stage("recording baseline")
    run.images("baseline", work)

    windows = desc.get("windows_entry")
    if windows:
        run.stage("creating the Windows firmware boot entry")
        run.vm = vm = VM(run, "nvram", desc, fw)
        vm.login()
        vm.mount_shares()
        disks = vm.resolve(desc)
        cmd = ["efibootmgr", "-c", "-d", disks[windows["disk"]], "-p", str(windows["number"]),
               "-L", windows["label"], "-l", windows["loader"]]
        vm.command(shlex.join(cmd))
        log_efi(run, vm.command("efibootmgr -v"))
        vm.poweroff()
        stop_vm(run)
        run.images("baseline-nvram", work)
        entries = images.nvram_boot_entries(os.path.join(work, "vars.fd"))
        esp = images.part_by_number(images.disk_path(work, desc, windows["disk"]), windows["number"])
        saved = [e for e in entries if images.nvram_label(e) == windows["label"]]
        run.result(len(saved) == 1 and esp["uuid"].lower() in saved[0].lower()
                   and ("File(" + windows["loader"] + ")") in saved[0],
                   "Windows Boot Manager saved in NVRAM with the existing ESP and loader")

    run.stage("booting the live ISO")
    run.vm = vm = VM(run, "live", desc, fw)
    vm.login()
    run.result(True, "live ISO booted to a serial shell")
    vm.mount_shares()
    run.result(True, "repository shared over 9p")
    disks = vm.resolve(desc)
    plan = render_plan(run, desc, disks)

    if a.smoke:
        run.say("INFO plan:\n" + plan.rstrip())
        vm.command("bash /repo/core/install.sh --advanced --dry-run --plan /vmcontrol/plan", 300)
        run.result(True, "installer accepted the rendered plan in a dry run")
        run.stage("powering off the live ISO")
        vm.poweroff()
        stop_vm(run)
        run.images("check-unchanged", work)
        if windows:
            before = read_json(os.path.join(work, "baseline.json"))["nvram"]
            now = images.nvram_boot_entries(os.path.join(work, "vars.fd"))
            old = [e for e in before if images.nvram_label(e) == windows["label"]]
            run.result(bool(old) and all(e in now for e in old),
                       "Windows Boot Manager persisted across the second live boot")
        return

    shared_before = None
    if desc.get("shared_esp"):
        shared_before = shared_guest_snapshot(vm, desc, disks)
        write(os.path.join(work, "shared-before.json"), json.dumps(shared_before, indent=2))

    password = secrets.token_hex(12)
    run.secrets.append(password)
    run.stage("preparing the live ISO and installing")
    vm.command(PREPARE_INSTALL_SCRIPT, 900)
    run.result(True, "keyring initialized and repository copied into the guest")
    install(run, vm, desc, disks, password)
    if shared_before is not None:
        shared_after = shared_guest_snapshot(vm, desc, disks)
        write(os.path.join(work, "shared-after.json"), json.dumps(shared_after, indent=2))
        old, new = shared_before["files"], shared_after["files"]
        run.result(bool(old) and all(new.get(k) == v for k, v in old.items()),
                   "shared ESP: sha256 of every pre-existing file is unchanged")
        run.result("/EFI/demiarch" in shared_after["directories"],
                   "shared ESP: EFI/demiarch exists")
        run.result(bool(shared_before["order"]) and
                   all(n in shared_after["order"] for n in shared_before["order"]),
                   "shared ESP: BootOrder retains all original entries")
        run.result(all(k.startswith("/EFI/demiarch/") for k in new if k not in old),
                   "shared ESP: new files are only under EFI/demiarch")

    run.stage("enabling serial login in the installed system")
    vm.command(enable_serial(desc, disks, password), 300)
    run.result(True, "serial console and test root login enabled in the installed system")
    vm.poweroff()
    stop_vm(run)

    run.stage("checking disks after installation")
    run.images("check", work)
    run.sizes()

    run.stage("booting the installed system")
    run.vm = vm = VM(run, "installed", desc, fw)
    vm.login(password)
    run.result(True, "installed system booted standalone and root logged in over serial")
    entries = log_efi(run, vm.command("efibootmgr -v", 300))
    loader = "efi" + chr(92) + ("demiarch" if desc.get("shared_esp") else "arch-limine") + chr(92) + "bootx64.efi"
    run.result(any(e.startswith(LIMINE) and loader in e.lower()
                   for e in entries.values()),
               "installed system: demiArch boot entry exists")
    baseline = read_json(os.path.join(work, "baseline.json"))
    if windows:
        original = next(e for e in baseline["nvram"] if images.nvram_label(e) == windows["label"])
        guid = re.search(r"HD\(\d+,GPT,([0-9a-fA-F-]+),", original)
        current = entries.get(original[:8], "")
        run.result(current.startswith(windows["label"]) and guid is not None
                   and guid.group(1).lower() in current.lower(),
                   "installed system: Windows Boot Manager is still listed")
    for disk_id, number, path in desc["kept_files"]:
        expected = baseline["files"][f"{disk_id}:{number}:{path}"]
        part = part_name(disks[disk_id], number)
        got = vm.command(build_preserved_check_command(part, path))
        run.result(expected is not None and expected in got,
                   f"installed system: {path} on {part} unchanged")
    check_fstab(run, vm, desc)
    home = vm.command(HOME_OWNER_SCRIPT)
    run.result(re.search(r"^testuser$", home, re.M) is not None,
               "installed system: the user's home directory is owned by the user")
    vm.poweroff()
    stop_vm(run)
    run.stage("checking disks after the standalone boot")
    run.images("check", work)

    if desc.get("shared_esp"):
        run.stage("booting the installed system a second time")
        # Keep the first installed boot's serial log for diagnosis.
        shutil.copyfile(os.path.join(work, "serial-installed.log"),
                        os.path.join(work, "serial-installed-first.log"))
        run.vm = vm = VM(run, "installed", desc, fw)
        vm.login(password)
        run.result(True, "installed system booted a second time and root logged in over serial")
        vm.command("systemctl is-system-running --wait >/dev/null || true; sync", 300)
        vm.poweroff()
        stop_vm(run)
        run.stage("checking disks after the second standalone boot")
        run.images("check", work, "--second-boot")


def read_active():
    if os.path.isfile(ACTIVE):
        with open(ACTIVE) as f:
            return f.read().strip()
    return ""


def kept_images_refusal(work, replace):
    """Message refusing to reuse a directory that still holds kept disk images, or None."""
    kept = disk_files_exist(work) if work and os.path.isdir(work) else []
    if not kept or replace:
        return None
    return (f"kept disk images remain in {work}: {', '.join(kept)}; "
            "delete them before reusing this directory, or pass --replace-kept to replace them")


def lock_write(lock, text):
    lock.seek(0)
    lock.truncate()
    lock.write(text)
    lock.flush()


def execute(a, fw):
    fd = os.open(ACTIVE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("another Advanced VM test is running; only one scenario may run at a time")
        previous = read_active()
        if previous and previous != a.workdir and os.path.isfile(os.path.join(previous, MARKER)):
            remove_control_scripts(previous)
        if previous and disk_files_exist(previous) and previous != a.workdir:
            raise Failure(f"disk images from a previous run remain in {previous}; "
                          "delete those disk images before running another scenario")
        if a.workdir:
            work = a.workdir
            if os.path.exists(work):
                if not os.path.isdir(work):
                    raise Failure(f"{work} is not a directory")
                if os.listdir(work) and not os.path.isfile(os.path.join(work, MARKER)):
                    raise Failure(f"{work} is not empty and was not created by this test; choose another directory")
            else:
                os.makedirs(work, mode=0o700)
            refusal = kept_images_refusal(work, a.replace_kept)
            if refusal:
                # Clean up scripts left by an earlier version without touching kept images.
                remove_control_scripts(work)
                raise Failure(refusal)
            for name in OWNED:
                remove(os.path.join(work, name))
        else:
            work = tempfile.mkdtemp(prefix="demiarch-vm-advanced-")
        write(os.path.join(work, MARKER), "Advanced VM test directory\n")
        lock_write(lock, work)
        run = Run(a, work)
        run.say(f"INFO work directory: {work}")

        def interrupted(signum, frame):
            raise Failure(f"interrupted by signal {signum}")
        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGINT, interrupted)
        if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
            signal.signal(signal.SIGHUP, interrupted)
        ok = False
        try:
            workflow(run, fw)
            ok = run.failures == 0
        except (Exception, SystemExit) as e:
            detail = str(e) if isinstance(e, (Failure, OSError)) else f"{type(e).__name__}: {e}"
            run.say(f"FAIL {detail}")
        finally:
            for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                signal.signal(signum, signal.SIG_IGN)
            try:
                try:
                    stop_vm(run)
                finally:
                    remove_control_scripts(work)
                if a.keep:
                    run.sizes()
                    run.say(f"INFO images kept in {work}; delete disk*.img there before another scenario")
                else:
                    for name in DISK_FILES:
                        remove(os.path.join(work, name))
                    lock_write(lock, "")
                run.stage("PASS" if ok else "FAIL")
            finally:
                run.log.close()
                scrub_logs(work, run.secrets)
        return 0 if ok else 1


def remove_control_scripts(work):
    control = os.path.join(work, "control")
    if os.path.islink(control) or not os.path.isdir(control):
        return
    for name in os.listdir(control):
        if name == "install.sh" or (name.startswith("command-") and name.endswith(".sh")):
            os.unlink(os.path.join(control, name))


def scrub_logs(work, secrets):
    """Final pass so no remaining log or test metadata contains a secret."""
    secrets = [s.encode() for s in secrets if s]
    if not secrets:
        return
    paths = [os.path.join(work, name) for name in sorted(os.listdir(work))
             if name.endswith(".log") or (name in OWNED and name not in DISK_FILES)]
    control = os.path.join(work, "control")
    if os.path.isdir(control) and not os.path.islink(control):
        paths += [os.path.join(control, name) for name in sorted(os.listdir(control))]
    for path in paths:
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        with open(path, "rb") as f:
            data = f.read()
        clean = data
        for s in secrets:
            clean = clean.replace(s, REDACTED)
        if clean != data:
            with open(path, "wb") as f:
                f.write(clean)


def main():
    parser = argparse.ArgumentParser(
        prog="run-vm-install-advanced.sh",
        description="Test the Advanced installer in a QEMU virtual machine using only disk image files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Environment:
  DEMIARCH_VM_TOOLS_ROOT       directory of tools, or an extracted distribution root
  DEMIARCH_OVMF_CODE, DEMIARCH_OVMF_VARS
                               UEFI firmware code and variable store template
  DEMIARCH_VM_ACCEL            tcg (default) or kvm
  DEMIARCH_VM_INSTALL_TIMEOUT  installation timeout in seconds (default 3600)

Examples:
  run-vm-install-advanced.sh --iso demiarch.iso --scenario dualboot
  run-vm-install-advanced.sh --iso demiarch.iso --scenario multi-nvme --smoke
""")
    parser.add_argument("--iso")
    parser.add_argument("--scenario", choices=list(SCENARIOS))
    parser.add_argument("--workdir", help="directory for images and logs (reuses a previous run's directory)")
    parser.add_argument("--smoke", action="store_true", help="only boot the live ISO and resolve the disks")
    parser.add_argument("--keep", action="store_true", help="keep disk images after the run")
    parser.add_argument("--replace-kept", action="store_true",
                        help="replace kept disk images left in --workdir instead of refusing to run")
    parser.add_argument("--dry-run", action="store_true", help="check requirements and show the steps without booting")
    parser.add_argument("--status", action="store_true", help="show the status of a run")
    a = parser.parse_args()
    try:
        if a.status:
            work = a.workdir or read_active()
            if not work or not os.path.isfile(os.path.join(safe(work), "status.json")):
                print("no run recorded; use --status --workdir DIR")
                return 1
            st = read_json(os.path.join(work, "status.json"))
            print(f"{st['scenario']}: {st['state']} ({work})")
            print("disk images present: " + (", ".join(disk_files_exist(work)) or "none"))
            return 0
        if not a.iso or not a.scenario:
            parser.error("--iso and --scenario are required")
        a.iso = regular(a.iso)
        if a.workdir:
            a.workdir = safe(a.workdir)
        root = os.environ.get("DEMIARCH_VM_TOOLS_ROOT")
        if root:
            os.environ["DEMIARCH_VM_TOOLS_ROOT"] = os.path.abspath(root)
        pre = subprocess.run([sys.executable, "-B", os.path.join(HERE, "images.py"),
                              "preflight", "qemu-system-x86_64"])
        if pre.returncode:
            raise Failure("required tools are missing")
        fw = firmware()
        if os.environ.get("DEMIARCH_VM_ACCEL", "tcg") not in ("tcg", "kvm"):
            raise Failure("DEMIARCH_VM_ACCEL must be tcg or kvm")
        if a.dry_run:
            refusal = kept_images_refusal(a.workdir, a.replace_kept)
            if refusal:
                raise Failure(refusal)
            print(f"scenario: {a.scenario}\niso: {a.iso}\nfirmware: {fw[0]}")
            print(f"workdir: {a.workdir or '(temporary directory)'}")
            print("steps: build images, baseline"
                  + (", create Windows boot entry, baseline NVRAM" if a.scenario.startswith("dualboot") else ""))
            print("then: boot live ISO, resolve disks by serial")
            print("then: check disks unchanged" if a.smoke else
                  "then: install with typed confirmations, check disks, boot installed system, check boot entries")
            print("images: " + ("kept" if a.keep else "deleted after the run"))
            return 0
        return execute(a, fw)
    except (Failure, OSError) as e:
        print(f"FAIL {e}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
