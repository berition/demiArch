#!/usr/bin/env bash
# The LTS fallback kernel on existing installs (issue #351). Fresh installs get linux-lts,
# linux-lts-headers and the /dA - Fallback Limine entry from install.sh (#134, labels #395);
# this gives the same to installs made before that. It runs before 30-kernel-options.sh, so a
# new fallback entry gets this computer's kernel options in the same run.
#
# Only Limine installs are changed: without /boot/limine.conf (or /boot/limine/limine.conf)
# nothing is installed and no bootloader file is touched. Missing packages are installed with
# pacman --needed. When nvidia-open is installed, which is built for the stock linux kernel
# only, it is replaced by nvidia-open-dkms with dkms and linux-headers, as install.sh chooses
# for two kernels. The fallback entry copies the cmdline and microcode of the entry that boots
# /vmlinuz-linux and is added after the existing entries, so the first entry stays the default.
# It is only added once the LTS kernel and its initramfs are in /boot. Existing entries and
# edits stay as they are; the old file is backed up first.
set -euo pipefail
source "$DEMIARCH_ROOT/lib/common.sh"
source "$DEMIARCH_ROOT/lib/packages.sh"

boot=${DEMIARCH_DESTDIR:-}/boot
conf=''
images=$boot
limine_path=
candidates=("$boot/limine.conf" "$boot/limine/limine.conf")
if [[ -e ${DEMIARCH_DESTDIR:-}/etc/demiarch/shared-esp ]]; then
  images=$boot/EFI/demiarch
  limine_path=/EFI/demiarch
  candidates=("$images/limine.conf")
  if [[ -L $boot/EFI || -L $images || -L $images/limine.conf ]]; then
    warn "the shared EFI configuration is a symbolic link, so it is left alone"
    exit 0
  fi
fi
for candidate in "${candidates[@]}"; do
  if [[ -f $candidate ]]; then conf=$candidate; break; fi
done
if [[ -z $conf ]]; then
  echo "no Limine config in $boot, so no LTS fallback kernel to add"
  exit 0
fi

dry=${DEMIARCH_DRY_RUN:-}
pkg_installed() { pacman -Qq -- "$1" >/dev/null 2>&1; }

# ─────────────────────────────────────────────────────────────────────────────── packages ──
want=(linux-lts linux-lts-headers)
swap_nvidia=0
if pkg_installed nvidia-open && ! pkg_installed nvidia-open-dkms; then
  swap_nvidia=1
  want+=(nvidia-open-dkms dkms linux-headers)
fi

todo=()
if [[ -n ${DEMIARCH_SKIP_PACKAGES:-} ]]; then
  left=$(missing_list "${want[*]}")
  [[ -z ${left// /} ]] || echo "packages left alone (--skip-packages): $left"
else
  read -ra todo < <(missing_list "${want[*]}")
  # nvidia-open-dkms provides nvidia-open, so pacman -T does not always list it.
  if (( swap_nvidia )) && [[ " ${todo[*]} " != *" nvidia-open-dkms "* ]]; then
    todo+=(nvidia-open-dkms)
  fi
fi

if (( ${#todo[@]} )); then
  if [[ -n $dry ]]; then
    echo "would install: ${todo[*]}"
    (( swap_nvidia )) && echo "would replace nvidia-open with nvidia-open-dkms"
  else
    if (( swap_nvidia )); then
      # nvidia-open-dkms conflicts with nvidia-open, and with --noconfirm pacman keeps the
      # installed one. Both provide the same modules, so the old one is removed first.
      as_root pacman -Rdd --noconfirm -- nvidia-open
    fi
    if ! repo_install "${todo[@]}"; then
      if (( swap_nvidia )) && ! pkg_installed nvidia-open-dkms; then
        warn "nvidia-open-dkms did not install; putting nvidia-open back"
        repo_install nvidia-open || warn "could not put nvidia-open back"
      fi
      warn "could not install: ${todo[*]}"
      exit 1
    fi
    echo "installed: ${todo[*]}"
  fi
fi

# ─────────────────────────────────────────────────────────────────────────── Limine entry ──
LTS_TITLE='/dA - Fallback'
OLD_LTS_TITLE='/Arch Linux (LTS fallback)'

# lts_entry_present: the fallback title (new or old), or any entry that already boots the
# LTS kernel, except /dA - Recovery (26-limine-labels.sh), which boots the LTS kernel too.
lts_entry_present() {
  grep -qxF "$LTS_TITLE" "$conf" && return 0
  grep -qxF "$OLD_LTS_TITLE" "$conf" && return 0
  awk '
    function flush() { if (lts && !recovery) found = 1 }
    /^\// { flush(); lts = 0; recovery = ($0 ~ /^\/dA - Recovery[[:space:]]*$/); next }
    /^[[:space:]]*path:.*vmlinuz-linux-lts[[:space:]]*$/ { lts = 1 }
    END { flush(); exit !found }
  ' "$conf"
}

if lts_entry_present; then exit 0; fi

images_ready=1
[[ -f $images/vmlinuz-linux-lts && -f $images/initramfs-linux-lts.img ]] || images_ready=0
if (( ! images_ready )); then
  if [[ -n $dry ]] && (( ${#todo[@]} )); then
    echo "would add $LTS_TITLE to $conf once linux-lts is installed"
  else
    echo "linux-lts is not in $boot yet, so $LTS_TITLE is not added to $conf"
  fi
  exit 0
fi

# The entry that boots the stock kernel: the one install.sh writes, else the first entry
# whose path is /vmlinuz-linux.
entry=$(awk -v shared="$limine_path" '
  function flush() { if (block != "" && !found && (title == "/Arch Linux" || title == "/dA - Standard" || stock)) { out = block; found = 1 } }
  /^\/[^\/]/ {
    flush(); block = $0 "\n"; title = $0; sub(/[[:space:]]+$/, "", title); stock = 0; next
  }
  {
    if (block == "") next
    block = block $0 "\n"
    if (((shared == "" && $0 ~ /^[[:space:]]*path:.*\/vmlinuz-linux[[:space:]]*$/) || (shared != "" && $0 ~ /^[[:space:]]*path:[[:space:]]*boot\(\):\/EFI\/demiarch\/vmlinuz-linux[[:space:]]*$/))) stock = 1
  }
  END { flush(); printf "%s", out }
' "$conf")
cmdline=$(grep -m1 -E '^[[:space:]]*cmdline:' <<< "$entry" || true)
if [[ -z $entry || -z $cmdline ]]; then
  warn "no Limine entry booting /vmlinuz-linux in $conf, so $LTS_TITLE is not added"
  exit 0
fi
indent=${cmdline%%cmdline:*}

new=$(mktemp); trap 'rm -f "$new"' EXIT
cp "$conf" "$new"
# End with exactly one blank line before the new entry.
while [[ -s $new && -z $(tail -n 1 "$new" | tr -d '[:space:]') ]]; do
  sed -i '$ d' "$new"
done
[[ ! -s $new || -z $(tail -c 1 "$new") ]] || echo >> "$new"
{
  [[ ! -s $new ]] || echo
  echo "$LTS_TITLE"
  echo "${indent}protocol: linux"
  echo "${indent}path: boot():${limine_path}/vmlinuz-linux-lts"
  printf '%s\n' "$cmdline"
  # Microcode and any other module of the stock entry, then the LTS initramfs.
  grep -E '^[[:space:]]*module_path:' <<< "$entry" \
    | grep -Ev 'initramfs-linux(-fallback)?\.img[[:space:]]*$' || true
  echo "${indent}module_path: boot():${limine_path}/initramfs-linux-lts.img"
} >> "$new"

if [[ -n $dry ]]; then
  echo "would add $LTS_TITLE to $conf"
  exit 0
fi
managed_file "$new" "$conf" 644
echo "$LTS_TITLE is in $conf from the next boot"
