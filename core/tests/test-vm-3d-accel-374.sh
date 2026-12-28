#!/usr/bin/env bash
# Regression checks for VM 3D acceleration detection (#374).
# Saved machines are copied from fixtures/kvm-virtual-machine and given a display driver,
# a render node, and the virtio feature bits or the vmwgfx 3D answer.
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# managed_text installs through sudo when not root. Run the command directly instead.
sudo() { "$@"; }
export -f sudo

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# make_machine NAME VENDOR DEVICE DRIVER [RENDER] [EXTRA]: print the fake root.
# DRIVER is the kernel driver symlink. RENDER=render adds /dev/dri/renderD128.
# EXTRA is the virtio VirGL bit (1 or 0), or the vmwgfx 3D answer (1 or 0).
make_machine() {
  local name=$1 vendor=$2 device_id=$3 driver=$4 render=${5:-} extra=${6:-}
  local root=$work/$name/root pci
  pci=$root/sys/bus/pci/devices/0000:00:01.0
  rm -rf "${work:?}/$name"
  mkdir -p "$work/$name"
  cp -a "$fixtures/kvm-virtual-machine/root" "$root"
  printf '%s\n' "$vendor" > "$pci/vendor"
  printf '%s\n' "$device_id" > "$pci/device"
  if [[ -n $driver ]]; then
    mkdir -p "$root/sys/bus/pci/drivers/$driver"
    ln -s "../../../drivers/$driver" "$pci/driver"
  fi
  if [[ $render == render ]]; then
    mkdir -p "$root/sys/class/drm/renderD128" "$root/dev/dri"
    ln -s ../../../bus/pci/devices/0000:00:01.0 "$root/sys/class/drm/renderD128/device"
    : > "$root/dev/dri/renderD128"
  fi
  case $driver in
    virtio_gpu)
      if [[ -n $extra ]]; then
        mkdir -p "$pci/virtio0"
        # Bit 0 is VIRTIO_GPU_F_VIRGL. Bit 1 (EDID) is set either way.
        printf '%s100000000000000000000000000000000000000000000000000000000000000\n' "$extra" \
          > "$pci/virtio0/features"
      fi
      ;;
    vmwgfx)
      [[ -n $extra ]] && printf '%s\n' "$extra" > "$pci/.demiarch-3d"
      ;;
  esac
  printf '%s' "$root"
}

# write_outputs ROOT VIRT PREFIX: hardware.lua and session.env for that machine.
write_outputs() {
  local root=$1 virt=$2 prefix=$3
  DEMIARCH_SYSROOT=$root DEMIARCH_VIRT=$virt DEMIARCH_KEYMAP=us \
    DEMIARCH_DESTDIR=$work/$prefix-dest bash -c '
      DEMIARCH_ROOT=$1
      source "$DEMIARCH_ROOT/lib/packages.sh"
      source "$DEMIARCH_ROOT/lib/desktop.sh"
      desktop_machine_text > "$2"
      mkdir -p "$DEMIARCH_DESTDIR/etc/demiarch"
      desktop_session_env >/dev/null
    ' _ "$repo" "$work/$prefix.lua"
}

software_forced() {
  grep -qx 'LIBGL_ALWAYS_SOFTWARE=1' "$work/$1-dest/etc/demiarch/session.env" \
    && grep -qx 'hl.env("LIBGL_ALWAYS_SOFTWARE", "1")' "$work/$1.lua"
}

software_absent() {
  [[ -f $work/$1-dest/etc/demiarch/session.env && -f $work/$1.lua ]] || return 1
  ! grep -q 'LIBGL_ALWAYS_SOFTWARE' "$work/$1-dest/etc/demiarch/session.env" \
    && ! grep -q 'LIBGL_ALWAYS_SOFTWARE' "$work/$1.lua"
}

cursor_kept() {
  grep -qx 'WLR_NO_HARDWARE_CURSORS=1' "$work/$1-dest/etc/demiarch/session.env" \
    && grep -qx 'hl.env("WLR_NO_HARDWARE_CURSORS", "1")' "$work/$1.lua"
}

cursor_absent() {
  [[ -f $work/$1-dest/etc/demiarch/session.env && -f $work/$1.lua ]] || return 1
  ! grep -q 'WLR_NO_HARDWARE_CURSORS' "$work/$1-dest/etc/demiarch/session.env" \
    && ! grep -q 'WLR_NO_HARDWARE_CURSORS' "$work/$1.lua"
}

expect_software() {
  write_outputs "$2" "$3" "$1"
  software_forced "$1" && cursor_kept "$1"
}

expect_accelerated() {
  write_outputs "$2" "$3" "$1"
  software_absent "$1" && cursor_kept "$1" \
    && grep -qx -- '-- Virtual machine: the virtual GPU has 3D acceleration.' "$work/$1.lua"
}

expect_real_graphics() {
  write_outputs "$2" "$3" "$1"
  software_absent "$1" && cursor_absent "$1" && ! grep -q 'Virtual machine' "$work/$1.lua"
}

root=$(make_machine virtio-virgl 0x1af4 0x1050 virtio_gpu render 1)
check "VM virtio_gpu with VirGL does not force software rendering" \
  expect_accelerated virtio-virgl "$root" kvm

root=$(make_machine virtio-2d 0x1af4 0x1050 virtio_gpu render 0)
check "VM virtio_gpu without VirGL forces software rendering" \
  expect_software virtio-2d "$root" kvm

root=$(make_machine virtio-norender 0x1af4 0x1050 virtio_gpu '' 1)
check "VM virtio_gpu with VirGL but no render node forces software rendering" \
  expect_software virtio-norender "$root" kvm

root=$(make_machine vmwgfx-3d 0x15ad 0x0405 vmwgfx render 1)
check "VM vmwgfx with 3D does not force software rendering" \
  expect_accelerated vmwgfx-3d "$root" vmware

root=$(make_machine vmwgfx-2d 0x15ad 0x0405 vmwgfx render 0)
check "VM vmwgfx without 3D forces software rendering" \
  expect_software vmwgfx-2d "$root" vmware

root=$(make_machine vmwgfx-norender 0x15ad 0x0405 vmwgfx '' 1)
check "VM vmwgfx with 3D but no render node forces software rendering" \
  expect_software vmwgfx-norender "$root" vmware

root=$(make_machine qxl 0x1b36 0x0100 qxl render)
check "VM qxl forces software rendering" expect_software qxl "$root" kvm

root=$(make_machine bochs 0x1234 0x1111 bochs-drm render)
check "VM bochs forces software rendering" expect_software bochs "$root" kvm

root=$(make_machine vboxvideo 0x80ee 0xbeef vboxvideo '')
check "VM vboxvideo forces software rendering" expect_software vboxvideo "$root" oracle

root=$(make_machine unbound 0x1af4 0x1050 '' render)
check "VM display adapter with no driver forces software rendering" \
  expect_software unbound "$root" kvm

root=$(make_machine kvm-plain 0x1af4 0x1050 '' '')
check "saved KVM machine without DRM details still forces software rendering" \
  expect_software kvm-plain "$root" kvm

root=$(make_machine pass-nvidia 0x10de 0x2204 nvidia render)
check "VM with passthrough NVIDIA is unchanged" expect_real_graphics pass-nvidia "$root" kvm

root=$(make_machine pass-amd 0x1002 0x73bf amdgpu render)
check "VM with passthrough AMD is unchanged" expect_real_graphics pass-amd "$root" kvm

root=$(make_machine pass-intel 0x8086 0x9a49 i915 render)
check "VM with passthrough Intel is unchanged" expect_real_graphics pass-intel "$root" kvm

check "bare-metal NVIDIA is unchanged" \
  expect_real_graphics bare-nvidia "$fixtures/nvidia-desktop/root" none
check "bare-metal AMD is unchanged" \
  expect_real_graphics bare-amd "$fixtures/amd-desktop/root" none

# rewrite_machine HOME ROOT: run desktop_write_machine against an existing hardware.lua.
rewrite_machine() {
  ( HOME=$1 USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_SYSROOT=$2 \
    DEMIARCH_VIRT=kvm bash -c '
      DEMIARCH_ROOT=$1
      source "$DEMIARCH_ROOT/lib/packages.sh"
      source "$DEMIARCH_ROOT/lib/desktop.sh"
      desktop_write_machine >/dev/null
    ' _ "$repo" )
}

old_block='-- Virtual machine: draw with the software renderer.\nhl.env("LIBGL_ALWAYS_SOFTWARE", "1")\nhl.env("WLR_NO_HARDWARE_CURSORS", "1")\n'

upgrade_3d() {
  local home=$work/upgrade-home file root
  root=$(make_machine upgrade-virgl 0x1af4 0x1050 virtio_gpu render 1)
  file=$home/.config/hypr/hardware.lua
  mkdir -p "${file%/*}"
  printf -- "$old_block" > "$file"
  rewrite_machine "$home" "$root" || return 1
  ! grep -q 'LIBGL_ALWAYS_SOFTWARE' "$file" \
    && grep -qx 'hl.env("WLR_NO_HARDWARE_CURSORS", "1")' "$file" \
    && grep -qx -- '-- Virtual machine: the virtual GPU has 3D acceleration.' "$file"
}
check "existing VM hardware.lua drops software rendering when VirGL is present" upgrade_3d

keep_software() {
  local home=$work/keep-home file root
  root=$(make_machine keep-2d 0x1af4 0x1050 virtio_gpu render 0)
  file=$home/.config/hypr/hardware.lua
  mkdir -p "${file%/*}"
  printf -- "$old_block" > "$file"
  rewrite_machine "$home" "$root" || return 1
  grep -q 'LIBGL_ALWAYS_SOFTWARE' "$file" && grep -q 'WLR_NO_HARDWARE_CURSORS' "$file"
}
check "existing VM hardware.lua keeps software rendering without VirGL" keep_software

echo "$passed passed, $failed failed"
(( failed == 0 ))
