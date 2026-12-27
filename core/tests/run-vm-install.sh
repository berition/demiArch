#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Install demiArch in a QEMU virtual machine and check that it reaches the login screen and
# that Hyprland starts. This is slow, needs qemu and a network connection, and is not part of
# the quick test scripts. It uses KVM when /dev/kvm is usable.
#
#   core/tests/run-vm-install.sh
#
# Root is not needed when /dev/kvm is writable (for example, membership of the kvm group).
# Needs qemu, edk2-ovmf, libarchive (bsdtar), xorriso, mtools, python3 and ImageMagick.
#
# DEMIARCH_VM_WORK       scratch directory for the ISO, disk image and logs
#                        (default: ${TMPDIR:-/tmp}/demiarch-vm)
# DEMIARCH_VM_ARTIFACTS  where logs and screenshots are copied (default: $work/artifacts)
# DEMIARCH_ISO           an Arch ISO to use instead of downloading the current one
# DEMIARCH_OVMF_CODE     UEFI firmware code image (default: first pair found below)
# DEMIARCH_OVMF_VARS     UEFI variable store template (default: first pair found below)
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
work=${DEMIARCH_VM_WORK:-${TMPDIR:-/tmp}/demiarch-vm}
iso=${DEMIARCH_ISO:-$work/archlinux-x86_64.iso}
disk=$work/disk.qcow2
vars=$work/OVMF_VARS.fd
artifacts=${DEMIARCH_VM_ARTIFACTS:-$work/artifacts}
serial_port=4444
http_port=8765
iso_mirror=https://geo.mirror.pkgbuild.com/iso/latest
mkdir -p "$work" "$artifacts"

# Firmware code and variable images must come from the same build, so they are found in pairs:
# current Arch edk2-ovmf first, then older Arch names, then Debian and Fedora layouts.
ovmf_pairs=(
  "/usr/share/edk2/x64/OVMF_CODE.4m.fd /usr/share/edk2/x64/OVMF_VARS.4m.fd"
  "/usr/share/edk2-ovmf/x64/OVMF_CODE.fd /usr/share/edk2-ovmf/x64/OVMF_VARS.fd"
  "/usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_VARS_4M.fd"
  "/usr/share/OVMF/OVMF_CODE.fd /usr/share/OVMF/OVMF_VARS.fd"
  "/usr/share/edk2/ovmf/OVMF_CODE.fd /usr/share/edk2/ovmf/OVMF_VARS.fd"
)
ovmf_code=${DEMIARCH_OVMF_CODE:-}
ovmf_vars=${DEMIARCH_OVMF_VARS:-}
if [[ -z $ovmf_code || -z $ovmf_vars ]]; then
  for ovmf_pair in "${ovmf_pairs[@]}"; do
    read -r pair_code pair_vars <<< "$ovmf_pair"
    if [[ -r $pair_code && -r $pair_vars ]]; then
      ovmf_code=${ovmf_code:-$pair_code}
      ovmf_vars=${ovmf_vars:-$pair_vars}
      break
    fi
  done
fi

[[ -n $ovmf_code && -r $ovmf_code ]] \
  || { echo "OVMF code is missing (install edk2-ovmf or set DEMIARCH_OVMF_CODE)" >&2; exit 1; }
[[ -n $ovmf_vars && -r $ovmf_vars ]] \
  || { echo "OVMF vars are missing (install edk2-ovmf or set DEMIARCH_OVMF_VARS)" >&2; exit 1; }
command -v qemu-system-x86_64 >/dev/null \
  || { echo "qemu-system-x86_64 is missing" >&2; exit 1; }
if [[ -w /dev/kvm ]]; then
  accel=kvm; cpu=host
else
  accel=tcg; cpu=qemu64
  echo "KVM is not usable here. The install still runs with software emulation, slowly."
fi

if [[ ! -f $iso ]]; then
  echo "downloading the current Arch ISO"
  curl -fL --retry 3 -o "$work/archlinux-x86_64.iso.partial" \
    "$iso_mirror/archlinux-x86_64.iso"
  curl -fsSL -o "$work/sha256sums.txt" "$iso_mirror/sha256sums.txt"
  (cd "$work" && mv archlinux-x86_64.iso.partial archlinux-x86_64.iso \
    && sha256sum -c sha256sums.txt --ignore-missing)
fi

# The stock ISO does not put a console on the serial port. UEFI reads the boot entry from
# the embedded FAT image, not from the ISO9660 copy, so that image is patched and written
# back. The installed system gets the same flag from the guest script.
serial_iso=$work/archlinux-serial.iso
if [[ ! -f $serial_iso || $iso -nt $serial_iso ]]; then
  echo "adding a serial console to the ISO boot entry"
  bsdtar -xOf "$iso" loader/entries/01-archiso-linux.conf \
    | sed 's/^options.*/& console=tty0 console=ttyS0,115200/' > "$work/01-archiso-linux.conf"
  rm -rf "$work/bootimg"
  mkdir -p "$work/bootimg"
  extract_log=$(xorriso -osirrox on -indev "$iso" -extract_boot_images "$work/bootimg" 2>&1)
  offset=$(printf '%s\n' "$extract_log" \
    | sed -n 's/.*eltorito_img2_uefi.img : offset=\([0-9][0-9]*\).*/\1/p')
  [[ -n $offset ]] || { echo "could not find the EFI image offset" >&2; exit 1; }
  mcopy -o -i "$work/bootimg/eltorito_img2_uefi.img" \
    "$work/01-archiso-linux.conf" ::/loader/entries/01-archiso-linux.conf
  cp -f "$iso" "$serial_iso"
  dd if="$work/bootimg/eltorito_img2_uefi.img" of="$serial_iso" bs=512 \
    seek=$((offset / 512)) conv=notrunc status=none
fi

rm -f "$disk"
qemu-img create -f qcow2 "$disk" 24G >/dev/null
cp "$ovmf_vars" "$vars"
tar -C "$repo" -czf "$work/demiarch.tar.gz" \
  --exclude .git --exclude hardware.conf --exclude local.conf .

cat > "$work/guest-install.sh" <<'GUEST'
#!/bin/bash
set -euo pipefail
echo "guest: fetching demiArch"
mkdir -p /root/demiarch
# 10.0.2.2 is the host as seen from QEMU's user-mode network.
curl -fL --retry 30 --retry-delay 2 --retry-all-errors -o /tmp/demiarch.tar.gz \
  http://10.0.2.2:8765/demiarch.tar.gz
tar -xzf /tmp/demiarch.tar.gz -C /root/demiarch
echo "guest: disks"
lsblk -o NAME,SIZE,TYPE,TRAN
disk=$(lsblk -dbno NAME,SIZE,TYPE \
  | awk '$3=="disk" && $2+0 >= 20000000000 { print "/dev/" $1; exit }')
echo "guest: install disk $disk"
[[ -n $disk ]]
export DEMIARCH_DISKS=$disk
export DEMIARCH_USER=testuser
export DEMIARCH_PASSWORD=testpass
export DEMIARCH_HOSTNAME=demiarch
export DEMIARCH_TIMEZONE=UTC
export DEMIARCH_LOCALE=en_US.UTF-8
export DEMIARCH_KEYMAP=us
export DEMIARCH_YES=yes
export DEMIARCH_PROFILE=standard
export DEMIARCH_ASSUME_YES=1
bash /root/demiarch/core/install.sh
echo "guest: enabling a serial console on the installed system"
if [[ $disk =~ [0-9]$ ]]; then esp=${disk}p1; rootpart=${disk}p2
else esp=${disk}1; rootpart=${disk}2; fi
mkdir -p /mnt
mount -o subvol=@ "$rootpart" /mnt
mount "$esp" /mnt/boot
# Every cmdline, Standard, Fallback and Recovery, gets the serial console.
sed -i '/^[[:space:]]*cmdline:/ s/ rw\( \|$\)/ rw console=tty0 console=ttyS0,115200\1/' /mnt/boot/limine.conf
grep -n cmdline /mnt/boot/limine.conf
echo "guest: checking the kernels and Limine entries"
arch-chroot /mnt pacman -Q linux linux-lts linux-lts-headers
grep -qx '/dA - Standard' /mnt/boot/limine.conf
grep -qx '/dA - Fallback' /mnt/boot/limine.conf
grep -qx '/dA - Recovery' /mnt/boot/limine.conf
grep -qx '    path: boot():/vmlinuz-linux-lts' /mnt/boot/limine.conf
grep -qx '    module_path: boot():/initramfs-linux-lts.img' /mnt/boot/limine.conf
[[ $(grep -c 'console=ttyS0' /mnt/boot/limine.conf) == 3 ]]
arch-chroot /mnt systemctl enable serial-getty@ttyS0.service
umount -R /mnt
echo DEMIARCH_INSTALL_OK
poweroff
GUEST

cat > "$work/guest-check.sh" <<'GUEST'
#!/bin/bash
set +e
sleep 20
systemctl is-active ly@tty2
systemctl is-enabled ly@tty2
systemctl is-enabled getty@tty2 || true
echo CHECK_GREETER_DONE
echo testpass | sudo -S tee -a /etc/ly/config.ini >/dev/null <<'EOF'
auto_login_user = testuser
auto_login_session = demiarch-hyprland
EOF
echo testpass | sudo -S systemctl restart ly@tty2
sleep 40
ps -eo user,args | grep -E 'ly-dm|ly@|Hyprland|hyprland|demiarch-session|waybar' | grep -v grep
echo HYPR_PROCS_DONE
echo '--- session env ---'
echo testpass | sudo -S cat /etc/demiarch/session.env
echo '--- hardware layer ---'
sed -n '1,80p' /home/testuser/.config/hypr/hardware.lua
echo '--- ly ---'
echo testpass | sudo -S journalctl -b -u ly@tty2 --no-pager -n 80
echo '--- hyprland mentions ---'
echo testpass | sudo -S journalctl -b --no-pager \
  | grep -i -E 'hyprland|demiarch-session|waybar|error' | tail -n 80
echo CHECK_DONE
poweroff
GUEST

python3 - <<PY &
import http.server, socketserver, os
os.chdir("$work")
socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("0.0.0.0", $http_port), http.server.SimpleHTTPRequestHandler)
httpd.serve_forever()
PY
http_pid=$!
qemu_pid=''
cleanup() { kill "$http_pid" "$qemu_pid" 2>/dev/null || true; }
trap cleanup EXIT

run_qemu() {
  local serial_log=$1
  shift
  rm -f "$work/qmp.sock"
  qemu-system-x86_64 \
    -machine "q35,accel=$accel" \
    -cpu "$cpu" \
    -m 2560 -smp 2 \
    -drive if=pflash,format=raw,readonly=on,file="$ovmf_code" \
    -drive if=pflash,format=raw,file="$vars" \
    -drive "file=$disk,if=virtio,format=qcow2" \
    "$@" \
    -nic user,model=virtio-net-pci \
    -device virtio-rng-pci \
    -vga virtio \
    -display none \
    -serial "tcp:127.0.0.1:${serial_port},server=on,wait=off" \
    -qmp "unix:$work/qmp.sock,server=on,wait=off" \
    -no-reboot \
    > "$serial_log.qemu" 2>&1 &
  qemu_pid=$!
}

# talk NAME LOGIN PASSWORD COMMAND SUCCESS TIMEOUT
# Drives the serial console until SUCCESS appears, and keeps the connection open long enough
# for the guest to power off. A screenshot is taken the first time each of these shows up:
# CHECK_GREETER_DONE, HYPR_PROCS_DONE.
talk() {
  python3 - "$work" "$serial_port" "$artifacts" "$@" <<'PY'
import json, os, socket, sys, time
work, port, artifacts, name, login, password, command, success, timeout = sys.argv[1:]
port, timeout = int(port), int(timeout)
end = time.time() + 180
sock = None
while time.time() < end and sock is None:
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    except OSError:
        time.sleep(0.5)
if sock is None:
    sys.exit("serial port never opened")
sock.settimeout(1)

def screendump(filename):
    qmp_path = os.path.join(work, "qmp.sock")
    if not os.path.exists(qmp_path):
        print("no qmp socket, skipping", filename)
        return
    q = socket.socket(socket.AF_UNIX)
    q.settimeout(10)
    q.connect(qmp_path)
    data = b""
    def recv():
        nonlocal data
        while b"\n" not in data:
            data += q.recv(65536)
        line, _, data = data.partition(b"\n")
        return json.loads(line.decode())
    recv()
    q.sendall(b'{"execute":"qmp_capabilities"}\n')
    recv()
    ppm = os.path.join(work, filename)
    request = {"execute": "screendump", "arguments": {"filename": ppm}}
    q.sendall(json.dumps(request).encode() + b"\n")
    print("screendump", filename, recv())
    png = os.path.join(artifacts, filename.replace(".ppm", ".png"))
    os.system(f"convert {ppm} {png}")

buf = ""
sent_login = sent_password = sent_command = False
shots = set()
seen = None
deadline = time.time() + timeout
log = open(f"{work}/{name}.log", "w", errors="replace")
while time.time() < deadline:
    try:
        data = sock.recv(65536)
    except socket.timeout:
        data = b""
    if data:
        text = data.decode("utf-8", "replace")
        log.write(text)
        log.flush()
        buf += text
        if len(buf) > 500000:
            buf = buf[-250000:]
    markers = (("CHECK_GREETER_DONE", "greeter.ppm"), ("HYPR_PROCS_DONE", "hyprland.ppm"))
    for marker, picture in markers:
        if marker in buf and marker not in shots:
            shots.add(marker)
            try:
                screendump(picture)
            except Exception as exc:
                print("screenshot failed:", exc)
    if seen is None and success and success in buf:
        seen = time.time() + 60
    if seen is not None and time.time() > seen:
        log.close()
        sys.exit(0)
    if seen is not None:
        continue
    low = buf.lower()
    if not sent_login and "login:" in low:
        time.sleep(0.4)
        sock.sendall((login + "\n").encode())
        sent_login = True
        buf = ""
        continue
    if sent_login and password and not sent_password and "assword" in buf:
        time.sleep(0.3)
        sock.sendall((password + "\n").encode())
        sent_password = True
        buf = ""
        continue
    ready = sent_login and (not password or sent_password)
    tail = buf.rstrip()
    at_prompt = "~" in tail[-40:] and (tail.endswith("#") or tail.endswith("$"))
    if ready and not sent_command and at_prompt:
        time.sleep(0.4)
        sock.sendall((command + "\n").encode())
        sent_command = True
        buf = ""
log.close()
sys.exit(f"{name}: timed out waiting for {success or 'the command'}")
PY
}

echo "booting the Arch ISO ($accel)"
run_qemu "$work/install" -cdrom "$serial_iso" -boot order=d
talk install root "" \
  "curl -fsSL http://10.0.2.2:$http_port/guest-install.sh -o /root/guest-install.sh \
&& bash /root/guest-install.sh" \
  DEMIARCH_INSTALL_OK 5400
echo "install finished; waiting for the virtual machine to power off"
wait "$qemu_pid" || true
qemu_pid=''

echo "booting the installed system"
run_qemu "$work/boot" -boot order=c
talk boot testuser testpass \
  "curl -fsSL http://10.0.2.2:$http_port/guest-check.sh -o /home/testuser/guest-check.sh \
&& bash /home/testuser/guest-check.sh" \
  CHECK_DONE 900
wait "$qemu_pid" || true
qemu_pid=''
cp "$work/install.log" "$work/boot.log" "$artifacts/" 2>/dev/null || true
cp "$work"/*.png "$artifacts/" 2>/dev/null || true
echo "logs: $work/install.log $work/boot.log"
awk '/CHECK_GREETER_DONE/,/CHECK_DONE/' "$work/boot.log"
