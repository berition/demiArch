# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch hardware detection. Plain bash reading /sys and /proc, so it works the same on the
# Arch ISO and on an installed system, without root. The hardware tool and install.sh both use
# it, and it needs no other demiArch file:
#
#   source "$DEMIARCH_ROOT/lib/hardware.sh"
#   hardware_detect      fill the HW_* variables below from this machine
#   hardware_conf        print them as hardware.conf (KEY="value" lines)
#
# It only reads. Nothing here changes the machine.
#
# DEMIARCH_SYSROOT points every read at another directory holding a fake sys/ and proc/ tree,
# which is how core/tests/ checks it against saved machines. The few commands that can't be
# pointed there (lspci for GPU names, lsblk for SATA serials, systemd-detect-virt) only run
# against the real root. DEMIARCH_VIRT presets the virtualization answer, such as none or kvm.
# ──────────────────────────────────────────────────────────────────────────────────────────────

HARDWARE_CONF_VERSION=1

# ──────────────────────────────────────────────────────────────────────────────────── basics ──
# hardware_root: the directory every read is relative to, empty for the real root.
hardware_root() {
  local root=${DEMIARCH_SYSROOT:-}
  [[ $root == / ]] && root=''
  printf '%s' "$root"
}

# hardware_on_real_root: true when reading this machine, not a test fixture.
hardware_on_real_root() { [[ -z $(hardware_root) ]]; }

# hardware_read FILE: the first line of FILE with spaces trimmed, or nothing. Never fails.
hardware_read() {
  local line=''
  [[ -r $1 ]] || return 0
  IFS=$' \t' read -r line < "$1" || true
  printf '%s' "$line"
}

# hardware_trim TEXT: TEXT without leading or trailing spaces.
hardware_trim() {
  local text=$1
  text=${text#"${text%%[![:space:]]*}"}
  printf '%s' "${text%"${text##*[![:space:]]}"}"
}

# hardware_size BYTES: a size in the decimal units drives are sold in, like 1TB or 512GB.
hardware_size() {
  local bytes=$1 unit index=0
  local -a units=(B KB MB GB TB PB)
  local whole=$bytes remainder=0
  while (( whole >= 1000 && index < ${#units[@]} - 1 )); do
    remainder=$(( whole % 1000 )); whole=$(( whole / 1000 )); index=$(( index + 1 ))
  done
  unit=${units[index]}
  if (( whole < 10 && index > 0 )); then
    printf '%d.%d%s' "$whole" $(( remainder / 100 )) "$unit"
  else
    (( remainder >= 500 )) && whole=$(( whole + 1 ))
    printf '%d%s' "$whole" "$unit"
  fi
}

# ─────────────────────────────────────────────────────────────────────────────────── chassis ──
# SMBIOS chassis types that are portable: notebook-like, handheld, tablet, convertible.
HARDWARE_LAPTOP_CHASSIS_TYPES=' 8 9 10 11 14 30 31 32 '
# Types that are clearly not portable: desktop, tower, all-in-one, mini PC, server and so on.
HARDWARE_DESKTOP_CHASSIS_TYPES=' 3 4 5 6 7 13 15 16 17 23 24 28 29 34 35 36 '

# hardware_has_battery: true when a system battery is present. Batteries of mice, keyboards
# and controllers report scope "Device" and do not count.
hardware_has_battery() {
  local supply
  for supply in "$(hardware_root)"/sys/class/power_supply/*; do
    [[ $(hardware_read "$supply/type") == Battery ]] || continue
    [[ $(hardware_read "$supply/scope") == Device ]] && continue
    return 0
  done
  return 1
}

hardware_detect_chassis() {
  local dmi
  dmi=$(hardware_root)/sys/class/dmi/id
  HW_MACHINE_VENDOR=$(hardware_read "$dmi/sys_vendor")
  HW_MACHINE_MODEL=$(hardware_read "$dmi/product_name")
  HW_CHASSIS_TYPE=$(hardware_read "$dmi/chassis_type")
  if hardware_has_battery; then HW_BATTERY=yes; else HW_BATTERY=no; fi

  # The chassis type decides when it is clear. When it isn't (Other, Unknown, or missing, as in
  # many virtual machines), a system battery means a laptop.
  if [[ $HARDWARE_LAPTOP_CHASSIS_TYPES == *" $HW_CHASSIS_TYPE "* ]]; then
    HW_CHASSIS=laptop
  elif [[ $HARDWARE_DESKTOP_CHASSIS_TYPES == *" $HW_CHASSIS_TYPE "* ]]; then
    HW_CHASSIS=desktop
  elif [[ $HW_BATTERY == yes ]]; then
    HW_CHASSIS=laptop
  else
    HW_CHASSIS=desktop
  fi
  return 0
}

# ───────────────────────────────────────────────────────────────────────────────── processor ──
hardware_detect_virtualization() {
  if [[ -n ${DEMIARCH_VIRT:-} ]]; then
    HW_VIRTUALIZATION=$DEMIARCH_VIRT
  elif hardware_on_real_root && command -v systemd-detect-virt >/dev/null; then
    # --vm: only a hypervisor counts. Without it systemd-detect-virt also names containers and
    # chroots, and demiarch install runs in the installer's arch-chroot, which once gave a
    # real NVIDIA desktop the virtual machine's software renderer.
    HW_VIRTUALIZATION=$(systemd-detect-virt --vm 2>/dev/null || true)
  else
    HW_VIRTUALIZATION=none
  fi
  HW_VIRTUALIZATION=${HW_VIRTUALIZATION:-none}
  return 0
}

# hardware_vm_guest_graphics: yes in a virtual machine with no real NVIDIA, AMD or Intel
# graphics passed through to it. Real graphics always win.
hardware_vm_guest_graphics() {
  [[ $HW_VIRTUALIZATION != none ]] || return 1
  [[ " ${HW_GPU_VENDORS:-} " != *" nvidia "* && " ${HW_GPU_VENDORS:-} " != *" amd "* \
    && " ${HW_GPU_VENDORS:-} " != *" intel "* ]]
}

# hardware_driver_name PATH: the kernel driver bound to a sysfs device, or nothing.
hardware_driver_name() {
  local link
  link=$(readlink "$1/driver" 2>/dev/null) || return 0
  printf '%s' "${link##*/}"
}

# hardware_render_node DEVICE: the /dev/dri/renderD* node of the DRM device DEVICE, if it has
# one. A render node alone does not mean 3D: virtio-gpu and vmwgfx create one either way.
hardware_render_node() {
  local device want node name
  device=$(readlink -f "$1" 2>/dev/null) || return 1
  want=$device
  for node in "$(hardware_root)"/sys/class/drm/renderD*; do
    [[ -e $node/device ]] || continue
    [[ $(readlink -f "$node/device" 2>/dev/null) == "$want" ]] || continue
    name=${node##*/}
    [[ -e "$(hardware_root)/dev/dri/$name" ]] || continue
    printf '%s' "$(hardware_root)/dev/dri/$name"
    return 0
  done
  return 1
}

# hardware_virtio_virgl DEVICE: yes when this virtio-gpu negotiated VIRTIO_GPU_F_VIRGL.
# /sys/bus/virtio/devices/virtioN/features is the negotiated feature bit string, and bit 0 is
# VIRGL. The virtio device sits under the PCI device.
hardware_virtio_virgl() {
  local child features
  for child in "$1"/virtio*; do
    [[ -r $child/features ]] || continue
    features=$(hardware_read "$child/features")
    [[ ${features:0:1} == 1 ]] && return 0
  done
  return 1
}

# hardware_vmwgfx_3d DEVICE NODE: yes when vmwgfx reports DRM_VMW_PARAM_3D.
# On a saved machine (DEMIARCH_SYSROOT) the answer is the file DEVICE/.demiarch-3d, because a
# fixture cannot answer an ioctl. Missing or unreadable means no.
hardware_vmwgfx_3d() {
  local device=$1 node=$2 answer
  if ! hardware_on_real_root; then
    answer=$(hardware_read "$device/.demiarch-3d")
    [[ $answer == 1 || $answer == yes ]]
    return
  fi
  command -v python3 >/dev/null 2>&1 || return 1
  python3 - "$node" <<'PY'
import fcntl, os, struct, sys
# DRM_IOCTL_VMW_GET_PARAM, DRM_VMW_PARAM_3D = 2. struct drm_vmw_getparam_arg is
# value (__u64), param (__u32), pad (__u32).
request = 0xC0106440
try:
    fd = os.open(sys.argv[1], os.O_RDWR)
except OSError:
    sys.exit(1)
try:
    buf = bytearray(struct.pack("QII", 0, 2, 0))
    fcntl.ioctl(fd, request, buf, True)
    value = struct.unpack("QII", buf)[0]
except OSError:
    sys.exit(1)
finally:
    os.close(fd)
sys.exit(0 if value == 1 else 1)
PY
}

# hardware_vm_3d_accel: yes when a virtual display adapter clearly has 3D acceleration:
# virtio-gpu with VirGL, or vmwgfx (VMware SVGA, or VirtualBox VMSVGA) reporting 3D.
# Anything unclear (no driver, no render node, qxl, bochs, cirrus, simpledrm, vboxvideo,
# virtio-gpu without VirGL) is no, so Hyprland keeps the software renderer.
hardware_vm_3d_accel() {
  local device class driver node
  for device in "$(hardware_root)"/sys/bus/pci/devices/*; do
    [[ -d $device ]] || continue
    class=$(hardware_read "$device/class")
    [[ $class == 0x03* ]] || continue
    driver=$(hardware_driver_name "$device")
    node=$(hardware_render_node "$device") || continue
    case $driver in
      virtio_gpu)
        hardware_virtio_virgl "$device" && return 0
        ;;
      vmwgfx)
        hardware_vmwgfx_3d "$device" "$node" && return 0
        ;;
    esac
  done
  return 1
}

# hardware_software_render: yes when Hyprland has to draw without a GPU: a virtual machine
# with no real NVIDIA, AMD or Intel graphics passed through, and no virtual GPU with clear
# 3D acceleration.
hardware_software_render() {
  hardware_vm_guest_graphics || return 1
  hardware_vm_3d_accel && return 1
  return 0
}

# kernel_cmdline_extra: kernel options this computer needs, each with a leading space (or
# nothing). AMD processors get iommu=pt: the IOMMU passes devices through instead of
# translating them, which stops AMD-Vi INVALID_DEVICE_REQUEST messages every few seconds.
kernel_cmdline_extra() {
  [[ ${HW_CPU_VENDOR:-} == amd ]] && printf ' iommu=pt'
  return 0
}

hardware_detect_cpu() {
  local cpuinfo key value vendor_id='' count=0
  cpuinfo=$(hardware_root)/proc/cpuinfo
  HW_CPU_MODEL=''
  if [[ -r $cpuinfo ]]; then
    while IFS=: read -r key value; do
      key=$(hardware_trim "$key")
      case $key in
        processor)  count=$(( count + 1 )) ;;
        vendor_id)  [[ -n $vendor_id ]] || vendor_id=$(hardware_trim "$value") ;;
        'model name') [[ -n $HW_CPU_MODEL ]] || HW_CPU_MODEL=$(hardware_trim "$value") ;;
      esac
    done < "$cpuinfo"
  fi
  HW_CPU_THREADS=$count
  case $vendor_id in
    GenuineIntel) HW_CPU_VENDOR=intel; HW_MICROCODE=intel-ucode ;;
    AuthenticAMD) HW_CPU_VENDOR=amd;   HW_MICROCODE=amd-ucode ;;
    *)            HW_CPU_VENDOR=other; HW_MICROCODE='' ;;
  esac
  # Inside a virtual machine the host loads microcode, and the guest needs no firmware.
  HW_FIRMWARE=linux-firmware
  if [[ $HW_VIRTUALIZATION != none ]]; then HW_MICROCODE=''; HW_FIRMWARE=''; fi
  return 0
}

hardware_detect_memory() {
  local key value unit
  HW_RAM_BYTES=0
  while read -r key value unit; do
    [[ $key == MemTotal: ]] && { HW_RAM_BYTES=$(( value * 1024 )); break; }
  done < <(cat "$(hardware_root)/proc/meminfo" 2>/dev/null || true)
  # The kernel keeps a few percent for itself, so 64 GiB shows as about 62.6. Round up to whole
  # GiB, and from 8 GiB on to an even number, which is how memory is sold.
  HW_RAM_GIB=$(( (HW_RAM_BYTES + 1073741823) / 1073741824 ))
  (( HW_RAM_GIB >= 8 && HW_RAM_GIB % 2 )) && HW_RAM_GIB=$(( HW_RAM_GIB + 1 ))
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────────────── GPU ──
# hardware_gpu_vendor PCI_VENDOR_ID: nvidia, amd, intel or other.
hardware_gpu_vendor() {
  case $1 in
    0x10de) echo nvidia ;;
    0x1002) echo amd ;;
    0x8086) echo intel ;;
    *)      echo other ;;
  esac
}

# hardware_nvidia_supported DEVICE_ID: true for Turing (GTX 16xx, RTX 20xx) and newer, which
# the current driver (nvidia-open, 590 and later) supports. Every Turing and newer chip has a
# PCI device id of 0x1e00 or above; Volta, Pascal, Maxwell and older are below it.
hardware_nvidia_supported() { (( $1 >= 0x1e00 )); }

hardware_detect_gpus() {
  local device class vendor id slot name
  HW_GPU_VENDOR=() HW_GPU_ID=() HW_GPU_SLOT=() HW_GPU_NAME=() HW_GPU_BOOT=()
  for device in "$(hardware_root)"/sys/bus/pci/devices/*; do
    class=$(hardware_read "$device/class")
    [[ $class == 0x03* ]] || continue   # 0x03: display controllers (VGA, 3D, other)
    vendor=$(hardware_read "$device/vendor"); id=$(hardware_read "$device/device")
    slot=${device##*/}
    name=''
    if hardware_on_real_root && command -v lspci >/dev/null; then
      name=$(lspci -s "$slot" -mm 2>/dev/null | awk -F'"' '{ print $6 }' || true)
    fi
    HW_GPU_VENDOR+=("$(hardware_gpu_vendor "$vendor")")
    HW_GPU_ID+=("${vendor#0x}:${id#0x}")
    HW_GPU_SLOT+=("$slot")
    HW_GPU_NAME+=("$name")
    if [[ $(hardware_read "$device/boot_vga") == 1 ]]; then HW_GPU_BOOT+=(yes)
    else HW_GPU_BOOT+=(no); fi
  done
  HW_GPU_COUNT=${#HW_GPU_VENDOR[@]}

  # The vendors, each once, in the order found.
  local each
  HW_GPU_VENDORS=''
  for each in "${HW_GPU_VENDOR[@]}"; do
    [[ " $HW_GPU_VENDORS " == *" $each "* ]] || HW_GPU_VENDORS+=${HW_GPU_VENDORS:+ }$each
  done

  # The primary GPU is the one the firmware used to show the boot screen.
  HW_GPU_PRIMARY=${HW_GPU_VENDOR[0]:-none}
  local index
  for index in "${!HW_GPU_BOOT[@]}"; do
    [[ ${HW_GPU_BOOT[index]} == yes ]] && { HW_GPU_PRIMARY=${HW_GPU_VENDOR[index]}; break; }
  done

  # A laptop with two GPUs is a hybrid: the integrated one drives the screen and the other is
  # switched on for games and heavy work (PRIME offload).
  HW_GPU_HYBRID=no
  [[ ${HW_CHASSIS:-} == laptop ]] && (( HW_GPU_COUNT >= 2 )) && HW_GPU_HYBRID=yes

  HW_NVIDIA_SUPPORTED=''
  for index in "${!HW_GPU_VENDOR[@]}"; do
    [[ ${HW_GPU_VENDOR[index]} == nvidia ]] || continue
    if hardware_nvidia_supported "0x${HW_GPU_ID[index]#*:}"; then
      HW_NVIDIA_SUPPORTED=${HW_NVIDIA_SUPPORTED:-yes}
    else
      HW_NVIDIA_SUPPORTED=no
    fi
  done
  return 0
}

# hardware_detect_kernels: the kernel packages installed, such as "linux linux-lts". The Arch
# ISO runs linux, and so does a fresh demiArch install.
hardware_detect_kernels() {
  local base name
  HW_KERNELS=''
  for base in "$(hardware_root)"/usr/lib/modules/*/pkgbase; do
    name=$(hardware_read "$base")
    [[ -n $name && " $HW_KERNELS " != *" $name "* ]] && HW_KERNELS+=${HW_KERNELS:+ }$name
  done
  # Sorted by name, so the order never depends on kernel versions.
  # shellcheck disable=SC2086  # one word per kernel is the point
  HW_KERNELS=$(printf '%s\n' $HW_KERNELS | sort | paste -sd ' ' -)
  HW_KERNELS=${HW_KERNELS:-linux}
  return 0
}

# hardware_choose_gpu_packages [KERNELS]: fill the driver choices from the GPUs found. KERNELS
# defaults to the detected ones; install.sh passes the kernel it is about to install.
#   HW_GPU_PACKAGES         official packages to install
#   HW_GPU_PACKAGES_32BIT   32-bit versions, which Steam and many games under Wine need. They
#                           come from the multilib repository, which Arch leaves off
#   HW_LIB32_DRIVERS        yes when those 32-bit drivers are installed (the default whenever
#                           there are any), no when local.conf turns them off
#   HW_GPU_AUR              AUR packages needed, only for NVIDIA cards older than Turing
#   HW_NVIDIA_DRIVER        the NVIDIA kernel driver package, or empty
#   HW_HYPRLAND_ENV         env lines the Hyprland machine layer should set
#   HW_GPU_OFFLOAD          on a hybrid laptop, how a program is run on the second GPU
hardware_choose_gpu_packages() {
  local kernels=${1:-$HW_KERNELS} kernel
  local -a packages=() packages_32bit=()
  HW_GPU_AUR='' HW_NVIDIA_DRIVER='' HW_HYPRLAND_ENV='' HW_GPU_OFFLOAD=''

  # Mesa is the OpenGL and video-decoding base for every vendor, and Hyprland needs it.
  (( HW_GPU_COUNT )) && { packages+=(mesa); packages_32bit+=(lib32-mesa); }

  if [[ " $HW_GPU_VENDORS " == *" amd "* ]]; then
    packages+=(vulkan-radeon); packages_32bit+=(lib32-vulkan-radeon)
  fi
  if [[ " $HW_GPU_VENDORS " == *" intel "* ]]; then
    packages+=(vulkan-intel intel-media-driver); packages_32bit+=(lib32-vulkan-intel)
  fi
  if [[ " $HW_GPU_VENDORS " == *" nvidia "* ]]; then
    if [[ $HW_NVIDIA_SUPPORTED == yes ]]; then
      # nvidia-open is built for the stock linux kernel. Any other kernel needs the DKMS
      # version, which builds the module for every kernel that has its headers installed.
      if [[ $kernels == linux ]]; then
        HW_NVIDIA_DRIVER=nvidia-open
        packages+=(nvidia-open)
      else
        HW_NVIDIA_DRIVER=nvidia-open-dkms
        packages+=(nvidia-open-dkms dkms)
        for kernel in $kernels; do packages+=("$kernel-headers"); done
      fi
      packages+=(nvidia-utils egl-wayland libva-nvidia-driver)
      packages_32bit+=(lib32-nvidia-utils)
      [[ $HW_GPU_HYBRID == yes ]] && packages+=(nvidia-prime)
      # On a desktop where NVIDIA drives the screens, Hyprland is told to use it for video
      # decoding and GLX. On a hybrid laptop the integrated GPU stays in charge, so not there.
      if [[ $HW_GPU_HYBRID == no && $HW_GPU_PRIMARY == nvidia ]]; then
        HW_HYPRLAND_ENV='LIBVA_DRIVER_NAME=nvidia __GLX_VENDOR_LIBRARY_NAME=nvidia'
      fi
    else
      # Pascal (GTX 10xx) and older: only the legacy driver from the AUR still supports them.
      # Until it is built, the open nouveau driver in mesa runs the card. In a hybrid laptop
      # that changes little day to day: the integrated GPU runs the screen either way, and
      # nouveau runs programs on the NVIDIA GPU with DRI_PRIME=1. The kms hook stays, since
      # nouveau is the driver in use.
      HW_GPU_AUR=nvidia-580xx-dkms
      packages+=(dkms)
      for kernel in $kernels; do packages+=("$kernel-headers"); done
    fi
  fi

  # How a hybrid laptop runs a program on its second GPU: prime-run with the NVIDIA driver,
  # DRI_PRIME=1 with the open drivers (AMD, or nouveau on an old NVIDIA card).
  if [[ $HW_GPU_HYBRID == yes ]]; then
    if [[ -n $HW_NVIDIA_DRIVER ]]; then HW_GPU_OFFLOAD=prime-run
    else HW_GPU_OFFLOAD=DRI_PRIME=1; fi
  fi

  HW_GPU_PACKAGES=${packages[*]}
  HW_GPU_PACKAGES_32BIT=${packages_32bit[*]}
  HW_LIB32_DRIVERS=no
  [[ -n $HW_GPU_PACKAGES_32BIT && $(hardware_local_setting LIB32_DRIVERS) != no ]] \
    && HW_LIB32_DRIVERS=yes
  return 0
}

# hardware_local_setting KEY: a personal choice from local.conf, or nothing. DEMIARCH_<KEY> in
# the environment wins, then the file named by DEMIARCH_LOCAL_CONF, then
# /etc/demiarch/local.conf. Parsed as plain KEY=VALUE text (like state_get), never sourced.
hardware_local_setting() {
  local key=$1 variable="DEMIARCH_$1" file line raw value='' found=0
  if [[ -n ${!variable:-} ]]; then printf '%s' "${!variable}"; return 0; fi
  [[ $key =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || return 0
  file=${DEMIARCH_LOCAL_CONF:-$(hardware_root)/etc/demiarch/local.conf}
  [[ -f $file && -r $file ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    # Strip leading whitespace and ignore comments / blank lines.
    line=${line#"${line%%[![:space:]]*}"}
    [[ -z $line || $line == \#* ]] && continue
    [[ $line == export[[:space:]]* ]] && {
      line=${line#export}
      line=${line#"${line%%[![:space:]]*}"}
    }
    if [[ $line == "$key="* ]]; then
      raw=${line#*=}
      raw=${raw#"${raw%%[![:space:]]*}"}
      if [[ $raw == \"* ]]; then
        raw=${raw#\"}
        raw=${raw%%\"*}
      elif [[ $raw == \'* ]]; then
        raw=${raw#\'}
        raw=${raw%%\'*}
      else
        raw=${raw%%#*}
        raw=${raw%"${raw##*[![:space:]]}"}
      fi
      value=$raw
      found=1
    fi
  done < "$file"
  (( found )) && printf '%s' "$value"
  return 0
}

# ────────────────────────────────────────────────────────────────────────────────────── boot ──
hardware_detect_boot() {
  local efi
  efi=$(hardware_root)/sys/firmware/efi
  if [[ -d $efi ]]; then
    HW_BOOT_MODE=uefi
    HW_UEFI_BITS=$(hardware_read "$efi/fw_platform_size")
    HW_UEFI_BITS=${HW_UEFI_BITS:-64}
  else
    HW_BOOT_MODE=bios
    HW_UEFI_BITS=''
  fi
  return 0
}

# hardware_detect_system: what the running system itself is built on. On the ISO these mean
# nothing, and install.sh sets them for the new system instead.
hardware_detect_system() {
  local root mountpoint type rest
  root=$(hardware_root)
  HW_ROOT_FILESYSTEM=''
  while read -r _ mountpoint type rest; do
    [[ $mountpoint == / ]] && HW_ROOT_FILESYSTEM=$type
  done < <(cat "$root/proc/mounts" 2>/dev/null || true)
  HW_BOOTLOADER=unknown
  if [[ -f $root/etc/demiarch/shared-esp ]]; then
    if [[ -f $root/boot/EFI/demiarch/limine.conf ]]; then HW_BOOTLOADER=limine; fi
  elif [[ -f $root/boot/limine.conf || -f $root/boot/limine/limine.conf ]]; then
    HW_BOOTLOADER=limine
  fi
  HW_STORAGE_DISKS='' HW_STORAGE_LAYOUT=''
  return 0
}

# ───────────────────────────────────────────────────────────────────────────────────── disks ──
# hardware_disk_kind BLOCK_DIR: nvme, ssd, hdd, usb, mmc or virtual.
hardware_disk_kind() {
  local block=$1 name=${1##*/} path
  path=$(readlink -f "$block" 2>/dev/null || printf '%s' "$block")
  case $name in
    nvme*)        echo nvme; return ;;
    vd*|xvd*)     echo virtual; return ;;
    mmcblk*)      echo mmc; return ;;
  esac
  # USB: the sysfs path runs through a USB controller, or lsblk reports the transport.
  if [[ $path == */usb* ]]; then echo usb
  elif hardware_on_real_root \
    && [[ $(lsblk -dno TRAN "/dev/$name" 2>/dev/null || true) == usb ]]; then echo usb
  elif [[ $(hardware_read "$block/queue/rotational") == 1 ]]; then echo hdd
  else echo ssd; fi
}

hardware_detect_disks() {
  local block name sectors serial model
  HW_DISK_NAME=() HW_DISK_BYTES=() HW_DISK_KIND=() HW_DISK_MODEL=() HW_DISK_SERIAL=()
  HW_DISK_REMOVABLE=() HW_DISK_READONLY=()
  for block in "$(hardware_root)"/sys/block/*; do
    name=${block##*/}
    case $name in
      nvme*n*|sd*|vd*|xvd*|hd*|mmcblk*) ;;
      *) continue ;;   # loop, ram, zram, dm, md and optical drives are never install targets
    esac
    [[ $name == mmcblk*boot* || $name == mmcblk*rpmb ]] && continue
    sectors=$(hardware_read "$block/size")
    (( ${sectors:-0} > 0 )) || continue   # an empty card reader
    serial=$(hardware_read "$block/device/serial")
    if [[ -z $serial ]] && hardware_on_real_root && command -v lsblk >/dev/null; then
      serial=$(lsblk -dno SERIAL "/dev/$name" 2>/dev/null || true)
    fi
    HW_DISK_NAME+=("/dev/$name")
    HW_DISK_BYTES+=("$(( sectors * 512 ))")   # sysfs always counts 512-byte sectors
    HW_DISK_KIND+=("$(hardware_disk_kind "$block")")
    model=$(hardware_read "$block/device/model")
    [[ -n $model ]] || model=$(hardware_read "$block/device/name")   # SD cards and eMMC
    HW_DISK_MODEL+=("$(hardware_trim "$model")")
    HW_DISK_SERIAL+=("$(hardware_trim "$serial")")
    if [[ $(hardware_read "$block/removable") == 1 ]]; then HW_DISK_REMOVABLE+=(yes)
    else HW_DISK_REMOVABLE+=(no); fi
    if [[ $(hardware_read "$block/ro") == 1 ]]; then HW_DISK_READONLY+=(yes)
    else HW_DISK_READONLY+=(no); fi
  done
  HW_DISK_COUNT=${#HW_DISK_NAME[@]}
  return 0
}

# hardware_disk_label INDEX: one line describing a disk for people, like
# "1TB  EXAMPLE-NVME-1TB  (NVMe SSD, serial 0000000000)".
hardware_disk_label() {
  local index=$1 kind details
  case ${HW_DISK_KIND[index]} in
    nvme) kind="NVMe SSD" ;;   ssd) kind=SSD ;;   hdd) kind="hard drive" ;;
    usb)  kind="USB drive" ;;  mmc) kind="SD card or eMMC" ;;  *) kind="virtual disk" ;;
  esac
  details=$kind${HW_DISK_SERIAL[index]:+, serial ${HW_DISK_SERIAL[index]}}
  printf '%s  %s  (%s)' "$(hardware_size "${HW_DISK_BYTES[index]}")" \
    "${HW_DISK_MODEL[index]:-Unnamed drive}" "$details"
}

# ──────────────────────────────────────────────────────────────────────────── network, input ──
hardware_detect_network() {
  local interface name
  HW_WIFI_INTERFACES='' HW_ETHERNET_INTERFACES=''
  for interface in "$(hardware_root)"/sys/class/net/*; do
    name=${interface##*/}
    [[ $name == lo || ! -e $interface/device ]] && continue   # loopback and virtual links
    if [[ -e $interface/wireless || -e $interface/phy80211 ]]; then
      HW_WIFI_INTERFACES+=${HW_WIFI_INTERFACES:+ }$name
    elif [[ $(hardware_read "$interface/type") == 1 ]]; then
      HW_ETHERNET_INTERFACES+=${HW_ETHERNET_INTERFACES:+ }$name
    fi
  done
  if [[ -n $HW_WIFI_INTERFACES ]]; then HW_WIFI=yes; else HW_WIFI=no; fi
  HW_BLUETOOTH=no
  local adapter
  for adapter in "$(hardware_root)"/sys/class/bluetooth/hci*; do
    [[ -e $adapter ]] && { HW_BLUETOOTH=yes; break; }
  done
  return 0
}

# Touchpads and touchscreens, from the kernel's input device list. A touchpad is named like one
# or is a clickpad (pointer and buttonpad properties). A touchscreen reports direct touch with
# absolute positions and is not a pen. Virtual devices are skipped.
hardware_detect_input() {
  local line name='' properties=0 absolute=no virtual=no lower
  HW_TOUCHPAD=no HW_TOUCHSCREEN=no
  _hardware_input_device() {
    lower=${name,,}
    # Virtual devices, such as a remote desktop's pointer, are not part of the machine.
    if [[ $virtual == yes ]]; then name='' properties=0 absolute=no virtual=no; return; fi
    if [[ $lower == *touchpad* || $lower == *trackpad* || $lower == *glidepoint* ]] \
      || (( (properties & 5) == 5 )); then
      HW_TOUCHPAD=yes
    elif (( properties & 2 )) && [[ $absolute == yes ]] \
      && [[ $lower != *pen* && $lower != *stylus* ]]; then
      HW_TOUCHSCREEN=yes
    fi
    name='' properties=0 absolute=no virtual=no
  }
  while IFS= read -r line; do
    case $line in
      'N: Name='*)  name=${line#N: Name=}; name=${name//\"/} ;;
      'B: PROP='*)  properties=$(( 16#${line#B: PROP=} )) ;;
      'B: ABS='*)   absolute=yes ;;
      'S: Sysfs=/devices/virtual/'*) virtual=yes ;;
      '')           [[ -n $name ]] && _hardware_input_device ;;
    esac
  done < <(cat "$(hardware_root)/proc/bus/input/devices" 2>/dev/null || true; echo)
  unset -f _hardware_input_device
  return 0
}

# Monitors, from the kernel's display connectors, so it works with or without a desktop
# running. Best effort: a driver that doesn't report connectors simply shows none.
hardware_detect_monitors() {
  local connector name mode
  HW_MONITOR=()
  for connector in "$(hardware_root)"/sys/class/drm/card*-*; do
    [[ $(hardware_read "$connector/status") == connected ]] || continue
    name=${connector##*/}; name=${name#card*-}
    mode=$(hardware_read "$connector/modes")
    case $name in
      eDP*|LVDS*|DSI*) HW_MONITOR+=("$name ${mode:-unknown} internal") ;;
      *)               HW_MONITOR+=("$name ${mode:-unknown} external") ;;
    esac
  done
  HW_MONITOR_COUNT=${#HW_MONITOR[@]}
  return 0
}

# ─────────────────────────────────────────────────────────────── monitor mode and scale ──
# Used when the hardware layer (hardware.lua) is generated: see desktop_machine_text.
# hardware_monitor_edid CONNECTOR: print the connector's EDID as decimal bytes, one per line.
# Nothing when there is no readable EDID with the fixed 8-byte header.
hardware_monitor_edid() {
  local file=$1/edid
  [[ -r $file && -s $file ]] || return 0
  od -An -v -tu1 "$file" 2>/dev/null | awk '
    { for (i = 1; i <= NF; i++) b[n++] = $i }
    END {
      if (n < 128 || b[0] != 0 || b[7] != 0) exit
      for (i = 1; i <= 6; i++) if (b[i] != 255) exit
      for (i = 0; i < n; i++) print b[i]
    }'
}

# hardware_monitor_edid_info PREFERRED: read EDID bytes on stdin. PREFERRED is the WIDTHxHEIGHT
# the kernel lists first ("unknown" when it lists none). Prints three lines:
#   resolution  WIDTHxHEIGHT, or unknown
#   refresh     highest refresh rate found at that resolution, or empty
#   size        physical width and height in mm from the EDID, or 0 0
# Refresh rates come from the detailed timings (base block and CEA-861 extensions), the
# standard timings, and CEA video data blocks (the common VICs).
hardware_monitor_edid_info() {
  awk -v preferred="$1" '
    function dtd(o,   pix, ha, hb, va, vb, hz, hmm, vmm) {
      pix = b[o] + 256 * b[o + 1]
      if (pix == 0) return
      ha = b[o + 2] + 256 * int(b[o + 4] / 16)
      hb = b[o + 3] + 256 * (b[o + 4] % 16)
      va = b[o + 5] + 256 * int(b[o + 7] / 16)
      vb = b[o + 6] + 256 * (b[o + 7] % 16)
      if (ha == 0 || va == 0 || ha + hb == 0 || va + vb == 0) return
      if (int(b[o + 17] / 128) % 2 == 1) return   # interlaced
      hz = pix * 10000 / ((ha + hb) * (va + vb))
      modes[++count] = ha "x" va; rate[count] = hz
      if (!firstdtd) {
        firstdtd = ha "x" va
        hmm = b[o + 12] + 256 * int(b[o + 14] / 16)
        vmm = b[o + 13] + 256 * (b[o + 14] % 16)
        if (hmm > 0 && vmm > 0) { sizew = hmm; sizeh = vmm }
      }
    }
    function add(res, hz) { modes[++count] = res; rate[count] = hz }
    function vic(v,   table, k, kv, rh) {
      # CEA-861 VICs: "WIDTHxHEIGHT@refresh". Interlaced VICs are left out.
      split("1:640x480@60 2:720x480@60 3:720x480@60 4:1280x720@60 16:1920x1080@60 " \
        "17:720x576@50 18:720x576@50 19:1280x720@50 31:1920x1080@50 32:1920x1080@24 " \
        "33:1920x1080@25 34:1920x1080@30 60:1280x720@24 61:1280x720@25 62:1280x720@30 " \
        "63:1920x1080@120 64:1920x1080@100 65:1280x720@24 66:1280x720@25 67:1280x720@30 " \
        "68:1280x720@50 69:1280x720@60 70:1280x720@100 71:1280x720@120 72:1920x1080@24 " \
        "73:1920x1080@25 74:1920x1080@30 75:1920x1080@50 76:1920x1080@60 77:1920x1080@100 " \
        "78:1920x1080@120 79:1680x720@24 80:1680x720@25 81:1680x720@30 82:1680x720@50 " \
        "83:1680x720@60 84:1680x720@100 85:1680x720@120 86:2560x1080@24 87:2560x1080@25 " \
        "88:2560x1080@30 89:2560x1080@50 90:2560x1080@60 91:2560x1080@100 92:2560x1080@120 " \
        "93:3840x2160@24 94:3840x2160@25 95:3840x2160@30 96:3840x2160@50 97:3840x2160@60 " \
        "98:4096x2160@24 99:4096x2160@25 100:4096x2160@30 101:4096x2160@50 102:4096x2160@60 " \
        "103:3840x2160@24 104:3840x2160@25 105:3840x2160@30 106:3840x2160@50 107:3840x2160@60 " \
        "108:1280x720@48 109:1280x720@48 110:1680x720@48 111:1920x1080@48 112:1920x1080@48 " \
        "113:2560x1080@48 114:3840x2160@48 115:4096x2160@48 116:3840x2160@48 " \
        "117:3840x2160@100 118:3840x2160@120 119:3840x2160@100 120:3840x2160@120 " \
        "193:5120x2160@24 194:5120x2160@25 195:5120x2160@30 196:5120x2160@48 " \
        "197:5120x2160@50 198:5120x2160@60 199:5120x2160@100 200:5120x2160@120 " \
        "201:7680x4320@24 202:7680x4320@25 203:7680x4320@30 204:7680x4320@48 " \
        "205:7680x4320@50 206:7680x4320@60 207:7680x4320@100 208:7680x4320@120 " \
        "209:7680x4320@24 210:7680x4320@25 211:7680x4320@30 212:7680x4320@48 " \
        "213:7680x4320@50 214:7680x4320@60 215:7680x4320@100 216:7680x4320@120", table, " ")
      for (k in table) {
        split(table[k], kv, ":")
        if (kv[1] == v) { split(kv[2], rh, "@"); add(rh[1], rh[2] + 0); return }
      }
    }
    { for (f = 1; f <= NF; f++) b[n++] = $f }
    END {
      if (n == 0) exit
      if (n < 128) { print "resolution unknown"; print "refresh"; print "size 0 0"; exit }
      sizew = b[21] * 10; sizeh = b[22] * 10
      for (d = 0; d < 4; d++) dtd(54 + 18 * d)
      # Standard timings: horizontal pixels and refresh only.
      for (s = 38; s < 54; s += 2) {
        if (b[s] <= 1 && b[s + 1] <= 1) continue
        ha = (b[s] + 31) * 8
        aspect = int(b[s + 1] / 64)
        if (aspect == 0) va = (b[19] >= 4 || b[18] > 1) ? ha * 10 / 16 : ha
        else if (aspect == 1) va = ha * 3 / 4
        else if (aspect == 2) va = ha * 4 / 5
        else va = ha * 9 / 16
        add(ha "x" va, (b[s + 1] % 64) + 60)
      }
      blocks = b[126]
      for (e = 1; e <= blocks && 128 * (e + 1) <= n; e++) {
        base = 128 * e
        if (b[base] != 2) continue
        end = b[base + 2]
        if (end == 0) end = 127
        p = 4
        while (end > 4 && p < end && base + p < n) {
          tag = int(b[base + p] / 32); len = b[base + p] % 32
          if (tag == 2) for (q = 1; q <= len; q++) vic(b[base + p + q] % 128)
          p += len + 1
        }
        if (end >= 4) for (o = end; o + 18 <= 127; o += 18) dtd(base + o)
      }
      res = preferred
      if (res !~ /^[0-9]+x[0-9]+$/) res = firstdtd ? firstdtd : "unknown"
      best = 0
      for (i = 1; i <= count; i++) if (modes[i] == res && rate[i] > best) best = rate[i]
      out = ""
      if (best > 0 && best < 1000) {
        rounded = int(best + 0.5)
        if (best - rounded < 0.1 && rounded - best < 0.1) out = rounded
        else out = sprintf("%.2f", best)
      }
      print "resolution " res
      print "refresh " out
      print "size " sizew + 0 " " sizeh + 0
    }'
}

hardware_monitor_scale() {
  local mw=$4 mh=$5
  [[ -n $mw ]] || mw=0
  [[ -n $mh ]] || mh=0
  awk -v w="$1" -v h="$2" -v internal="$3" -v mw="$mw" -v mh="$mh" 'BEGIN {
    if (w !~ /^[0-9]+$/ || h !~ /^[0-9]+$/ || w < 1 || h < 1) { print "1"; exit }
    split("1 1.25 1.5 2", steps, " ")
    ppi = 0
    mw += 0; mh += 0
    if (mw > 0 && mh > 0) {
      diag = sqrt(mw * mw + mh * mh) / 25.4
      ratio = (mw / mh) / (w / h)
      placeholder = (mw == 160 && mh == 90) || (mw == 1600 && mh == 900) \
        || (mw == 1600 && mh == 1000)
      if (!placeholder && diag >= 7 && diag <= 110 && ratio > 0.8 && ratio < 1.25)
        ppi = sqrt(w * w + h * h) / diag
    }
    if (ppi > 0) {
      if (ppi < 140) want = 1
      else if (ppi < 170) want = 1.25
      else if (ppi < 210) want = 1.5
      else want = 2
    } else if (internal == "internal") {
      if (h >= 2000) want = 2
      else if (h >= 1400) want = 1.5
      else want = 1
    } else {
      if (h >= 2800) want = 2
      else if (h >= 2000) want = 1.5
      else want = 1
    }
    # 5K and 8K desktop screens: 2 gives a 1440p-sized workspace.
    if (internal != "internal" && h >= 2880) want = 2
    large = (ppi > 0 && ppi < 80)
    if (!large) {
      if (h >= 2000 && want < 1.5) want = 1.5
      if (internal == "internal") {
        if (h >= 2000 && want < 2) want = 2
        else if (h >= 1400 && want < 1.5) want = 1.5
      }
    }
    # 1080p and smaller laptop panels are comfortable at 1 unless very dense.
    if (internal == "internal" && h <= 1200 && !(ppi >= 180)) want = 1
    best = 0; bestdiff = 99
    for (i = 1; i <= 4; i++) {
      s = steps[i] + 0
      lw = w / s; lh = h / s
      dw = lw - int(lw + 0.5); if (dw < 0) dw = -dw
      dh = lh - int(lh + 0.5); if (dh < 0) dh = -dh
      if (dw > 0.001 || dh > 0.001) continue
      diff = s - want; if (diff < 0) diff = -diff
      if (diff < bestdiff - 0.001 || (diff < bestdiff + 0.001 && s > best)) {
        best = s; bestdiff = diff
      }
    }
    if (best == 0) best = 1
    printf "%g\n", best
  }'
}

# hardware_monitor_settings NAME MODE PLACE: print "MODE SCALE" for one detected monitor.
# MODE becomes "WIDTHxHEIGHT@REFRESH" when the EDID shows a refresh rate for that resolution.
# When no refresh rate can be read (no EDID, a broken EDID, an EDID without a timing for
# that resolution, or NVIDIA's driver, which leaves sysfs edid empty), MODE is "preferred",
# so Hyprland uses the monitor's preferred mode instead of picking a lower-resolution
# high-refresh mode (such as 720p@120Hz on a 4K TV).
hardware_monitor_settings() {
  local name=$1 mode=$2 place=$3 connector='' candidate info res refresh mw=0 mh=0 scale width height
  for candidate in "$(hardware_root)"/sys/class/drm/card*-"$name"; do
    [[ -d $candidate && $(hardware_read "$candidate/status") == connected ]] || continue
    connector=$candidate
    break
  done
  res=$mode; refresh=''
  if [[ -n $connector ]]; then
    info=$(hardware_monitor_edid "$connector" | hardware_monitor_edid_info "$mode")
    # Without an EDID the kernel's resolution stays, with no refresh rate and no size.
    [[ -n $info ]] && res=$(sed -n 's/^resolution //p' <<< "$info")
    [[ -n $info ]] && refresh=$(sed -n 's/^refresh //p' <<< "$info")
    read -r mw mh <<< "$(sed -n 's/^size //p' <<< "$info")"
  fi
  [[ $res =~ ^[0-9]+x[0-9]+$ ]] || res=preferred
  [[ -n $mw ]] || mw=0
  [[ -n $mh ]] || mh=0
  if [[ $res == preferred ]]; then
    scale=1
  else
    width=$(cut -dx -f1 <<< "$res"); height=$(cut -dx -f2 <<< "$res")
    scale=$(hardware_monitor_scale "$width" "$height" "$place" "$mw" "$mh")
    # No readable rate: "preferred" avoids Hyprland's "highrr" dropping 4K TVs to 720p@120Hz.
    if [[ -n $refresh ]]; then res="$res@$refresh"; else res=preferred; fi
  fi
  printf '%s %s\n' "$res" "$scale"
}

# ──────────────────────────────────────────────────────────────────────────────────── detect ──
hardware_detect() {
  hardware_detect_virtualization
  hardware_detect_chassis
  hardware_detect_cpu
  hardware_detect_memory
  hardware_detect_gpus
  hardware_detect_kernels
  hardware_choose_gpu_packages "$HW_KERNELS"
  hardware_detect_boot
  hardware_detect_system
  hardware_detect_disks
  hardware_detect_network
  hardware_detect_input
  hardware_detect_monitors
  return 0
}

# ───────────────────────────────────────────────────────────────────────────── hardware.conf ──
# hardware_conf_line KEY VALUE: one KEY="value" line that bash can source safely.
hardware_conf_line() {
  local value=$2
  value=${value//\\/\\\\}; value=${value//\"/\\\"}
  value=${value//\$/\\\$}; value=${value//\`/\\\`}
  printf '%s="%s"\n' "$1" "$value"
}

# hardware_conf: print hardware.conf from the HW_* variables. Run hardware_detect first.
hardware_conf() {
  local index number
  cat <<'HEADER'
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch hardware file: what was detected on this machine. It is generated, so don't edit it;
# run "demiarch hardware --write" again instead. Personal choices belong in local.conf.
# ──────────────────────────────────────────────────────────────────────────────────────────────
HEADER
  hardware_conf_line HARDWARE_CONF_VERSION "$HARDWARE_CONF_VERSION"
  hardware_conf_line GENERATED "$(date '+%Y-%m-%dT%H:%M:%S%z')"
  echo
  echo '# Machine'
  hardware_conf_line MACHINE_VENDOR "$HW_MACHINE_VENDOR"
  hardware_conf_line MACHINE_MODEL "$HW_MACHINE_MODEL"
  hardware_conf_line CHASSIS "$HW_CHASSIS"
  hardware_conf_line CHASSIS_TYPE "$HW_CHASSIS_TYPE"
  hardware_conf_line BATTERY "$HW_BATTERY"
  hardware_conf_line VIRTUALIZATION "$HW_VIRTUALIZATION"
  hardware_conf_line BOOT_MODE "$HW_BOOT_MODE"
  hardware_conf_line UEFI_BITS "$HW_UEFI_BITS"
  echo
  echo '# Processor and memory'
  hardware_conf_line CPU_VENDOR "$HW_CPU_VENDOR"
  hardware_conf_line CPU_MODEL "$HW_CPU_MODEL"
  hardware_conf_line CPU_THREADS "$HW_CPU_THREADS"
  hardware_conf_line MICROCODE "$HW_MICROCODE"
  hardware_conf_line FIRMWARE "$HW_FIRMWARE"
  hardware_conf_line RAM_GIB "$HW_RAM_GIB"
  echo
  echo '# Graphics. GPU_n is "vendor pci-id slot boot-gpu name".'
  hardware_conf_line GPU_COUNT "$HW_GPU_COUNT"
  for index in "${!HW_GPU_VENDOR[@]}"; do
    number=$(( index + 1 ))
    hardware_conf_line "GPU_$number" "${HW_GPU_VENDOR[index]} ${HW_GPU_ID[index]} \
${HW_GPU_SLOT[index]} ${HW_GPU_BOOT[index]}${HW_GPU_NAME[index]:+ ${HW_GPU_NAME[index]}}"
  done
  hardware_conf_line GPU_VENDORS "$HW_GPU_VENDORS"
  hardware_conf_line GPU_PRIMARY "$HW_GPU_PRIMARY"
  hardware_conf_line GPU_HYBRID "$HW_GPU_HYBRID"
  hardware_conf_line GPU_OFFLOAD "$HW_GPU_OFFLOAD"
  hardware_conf_line NVIDIA_SUPPORTED "$HW_NVIDIA_SUPPORTED"
  hardware_conf_line NVIDIA_DRIVER "$HW_NVIDIA_DRIVER"
  hardware_conf_line GPU_PACKAGES "$HW_GPU_PACKAGES"
  hardware_conf_line GPU_PACKAGES_32BIT "$HW_GPU_PACKAGES_32BIT"
  hardware_conf_line LIB32_DRIVERS "$HW_LIB32_DRIVERS"
  hardware_conf_line GPU_AUR "$HW_GPU_AUR"
  hardware_conf_line HYPRLAND_ENV "$HW_HYPRLAND_ENV"
  hardware_conf_line KERNELS "$HW_KERNELS"
  echo
  echo '# Storage. DISK_n is "device bytes kind removable model / serial".'
  hardware_conf_line DISK_COUNT "$HW_DISK_COUNT"
  for index in "${!HW_DISK_NAME[@]}"; do
    number=$(( index + 1 ))
    hardware_conf_line "DISK_$number" "${HW_DISK_NAME[index]} ${HW_DISK_BYTES[index]} \
${HW_DISK_KIND[index]} ${HW_DISK_REMOVABLE[index]} \
${HW_DISK_MODEL[index]} / ${HW_DISK_SERIAL[index]}"
  done
  hardware_conf_line ROOT_FILESYSTEM "$HW_ROOT_FILESYSTEM"
  hardware_conf_line STORAGE_DISKS "$HW_STORAGE_DISKS"
  hardware_conf_line STORAGE_LAYOUT "$HW_STORAGE_LAYOUT"
  hardware_conf_line BOOTLOADER "$HW_BOOTLOADER"
  echo
  echo '# Network and input'
  hardware_conf_line WIFI "$HW_WIFI"
  hardware_conf_line WIFI_INTERFACES "$HW_WIFI_INTERFACES"
  hardware_conf_line ETHERNET_INTERFACES "$HW_ETHERNET_INTERFACES"
  hardware_conf_line BLUETOOTH "$HW_BLUETOOTH"
  hardware_conf_line TOUCHPAD "$HW_TOUCHPAD"
  hardware_conf_line TOUCHSCREEN "$HW_TOUCHSCREEN"
  echo
  echo '# Monitors connected when this was generated. MONITOR_n is "connector mode place".'
  hardware_conf_line MONITOR_COUNT "$HW_MONITOR_COUNT"
  for index in "${!HW_MONITOR[@]}"; do
    hardware_conf_line "MONITOR_$(( index + 1 ))" "${HW_MONITOR[index]}"
  done
}

# Local AI assistant (#610): whether this computer can reasonably run a local model.
# Plain bash, so the installer wizard can call it. Reads only.

# hardware_gpu_vram_mib: largest known GPU memory in MiB.
# Prints "unknown" when an NVIDIA GPU is present but its memory cannot be read.
# Prints 0 when no dedicated GPU memory is known (CPU-only or integrated graphics).
hardware_gpu_vram_mib() {
  local f v best=0 root nvidia=no unknown=no line got=no
  root=$(hardware_root)
  hardware_detect_gpus
  for v in "${HW_GPU_VENDOR[@]:-}"; do
    [[ $v == nvidia ]] && nvidia=yes
  done
  for f in "$root"/sys/class/drm/card[0-9]*/device/mem_info_vram_total; do
    [[ -r $f ]] || continue
    v=$(< "$f")
    [[ $v =~ ^[0-9]+$ ]] || continue
    v=$(( v / 1048576 ))
    (( v > best )) && best=$v
  done
  if [[ $nvidia == yes ]]; then
    if [[ -n ${DEMIARCH_NVIDIA_VRAM_MIB:-} ]]; then
      v=${DEMIARCH_NVIDIA_VRAM_MIB}
      [[ $v =~ ^[0-9]+$ ]] && (( v > best )) && best=$v
    elif [[ -z $root ]] && command -v nvidia-smi >/dev/null 2>&1; then
      while IFS= read -r line; do
        line=${line//[[:space:]]/}
        [[ $line =~ ^[0-9]+$ ]] || continue
        got=yes
        (( line > best )) && best=$line
      done < <(timeout 5 nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null || true)
      [[ $got == yes ]] || unknown=yes
    else
      unknown=yes
    fi
  fi
  if [[ $unknown == yes && $best -lt 5632 ]]; then
    echo unknown
  else
    echo "$best"
  fi
}

# hardware_assistant_free_gib: free space in GiB on the installed system, or the size of the
# disks chosen in the installer when still on the live ISO.
hardware_assistant_free_gib() {
  local disk bytes=0 total=0 disks kib
  if [[ -n ${DEMIARCH_ASSISTANT_FREE_GIB:-} ]]; then
    echo "${DEMIARCH_ASSISTANT_FREE_GIB}"
    return 0
  fi
  disks=${WIZ_DISKS:-${DEMIARCH_DISKS:-}}
  if [[ -n $disks ]] && on_iso; then
    for disk in $disks; do
      disk=${disk##*/}
      [[ -r $(hardware_root)/sys/block/$disk/size ]] || continue
      bytes=$(< "$(hardware_root)/sys/block/$disk/size")
      [[ $bytes =~ ^[0-9]+$ ]] || continue
      total=$(( total + bytes * 512 ))
    done
    echo $(( total / 1073741824 ))
    return 0
  fi
  kib=$(df -Pk / 2>/dev/null | awk 'NR==2 { print $4 }')
  [[ $kib =~ ^[0-9]+$ ]] || kib=0
  echo $(( kib / 1048576 ))
}

hardware_assistant_arch() {
  uname -m 2>/dev/null || echo unknown
}

# hardware_assistant_tier: qwen3.5:9b, qwen3.5:4b, or none.
# 9b needs 8 GB or more of VRAM and 16 GB of RAM. 4b needs 6 GB or more of VRAM and 16 GB of RAM.
# Unknown VRAM and CPU-only machines are not ticked; opting in uses 4b.
hardware_assistant_tier() {
  local vram ram
  hardware_detect_memory
  ram=${HW_RAM_GIB:-0}
  vram=$(hardware_gpu_vram_mib)
  if [[ $vram == unknown ]] || (( ram < 16 )); then
    echo none
    return 0
  fi
  if (( vram >= 7680 )); then echo qwen3.5:9b
  elif (( vram >= 5632 )); then echo qwen3.5:4b
  else echo none
  fi
}

hardware_assistant_model() {
  local tier
  tier=$(hardware_assistant_tier)
  if [[ $tier == none ]]; then echo qwen3.5:4b
  else echo "$tier"
  fi
}

hardware_assistant_default_on() {
  local tier free
  [[ $(hardware_assistant_arch) == x86_64 ]] || { echo no; return 0; }
  tier=$(hardware_assistant_tier)
  [[ $tier == none ]] && { echo no; return 0; }
  free=$(hardware_assistant_free_gib)
  [[ $free =~ ^[0-9]+$ ]] || free=0
  if (( free >= 15 )); then echo yes; else echo no; fi
}

hardware_assistant_size() {
  case $1 in
    qwen3.5:9b) echo "6.6-7.6 GB" ;;
    *) echo "3.3-4.0 GB" ;;
  esac
}
