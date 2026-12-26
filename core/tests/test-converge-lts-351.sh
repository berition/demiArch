#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks converge.d/25-lts-fallback.sh (issue #351): the LTS fallback kernel, its headers and
# the /Arch Linux (LTS fallback) Limine entry on installs made before #134. No root, no network,
# no real pacman: each case is a fake machine in a temporary folder (DEMIARCH_DESTDIR), and
# pacman and sudo are stubs that write down what they were asked.
#
#   core/tests/test-converge-lts-351.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_DESTDIR DEMIARCH_DRY_RUN DEMIARCH_SKIP_PACKAGES DEMIARCH_BACKUP_STAMP

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/.." && pwd)
fixtures=$tests_dir/fixtures
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# ───────────────────────────────────────────────────────────────────────────────────── stubs ──
# pacman: installed packages are lines in $FAKE/installed. Installing linux-lts puts its kernel
# and initramfs in /boot, as the package and the mkinitcpio hook do, unless FAKE_NO_IMAGES is
# set. FAKE_INSTALL_FAILS makes every install fail.
stubs=$work/stubs
mkdir -p "$stubs"
cat > "$stubs/pacman" <<'EOF'
#!/usr/bin/env bash
echo "pacman $*" >> "$FAKE/calls"
case $1 in
  -T) shift; for p in "$@"; do grep -qx -- "$p" "$FAKE/installed" || echo "$p"; done ;;
  -Qq|-Q) shift; [[ ${1:-} == -- ]] && shift
          grep -qx -- "${1:-}" "$FAKE/installed" || exit 1
          [[ $1 == -Q ]] && echo "$1 1-1"; exit 0 ;;
  -S) [[ -z ${FAKE_INSTALL_FAILS:-} ]] || exit 1
      for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$FAKE/installed"; done
      if grep -qx linux-lts "$FAKE/installed" && [[ -z ${FAKE_NO_IMAGES:-} ]]; then
        touch "$DEMIARCH_DESTDIR/boot/vmlinuz-linux-lts" "$DEMIARCH_DESTDIR/boot/initramfs-linux-lts.img"
      fi ;;
  -Rdd|-R) for p in "$@"; do [[ $p == -* ]] || sed -i "/^$p$/d" "$FAKE/installed"; done ;;
esac
EOF
printf '#!/bin/sh\nexec "$@"\n' > "$stubs/sudo"
chmod +x "$stubs/pacman" "$stubs/sudo"

# An install from before #134: the stock kernel entry only.
old_limine() {
  cat <<'EOF'
timeout: 5

/Arch Linux
    protocol: linux
    path: boot():/vmlinuz-linux
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet
    module_path: boot():/amd-ucode.img
    module_path: boot():/initramfs-linux.img
EOF
}

# fresh [PACKAGES...]: a new fake Limine machine with these packages installed.
fresh() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root/boot" "$FAKE/home"
  printf '%s\n' linux "$@" > "$FAKE/installed"
  : > "$FAKE/calls"
  old_limine > "$FAKE/root/boot/limine.conf"
  touch "$FAKE/root/boot/vmlinuz-linux" "$FAKE/root/boot/initramfs-linux.img"
  export FAKE
}

# module [VAR=VALUE...]: run the converge.d module on the fake machine.
module() {
  env PATH="$stubs:$PATH" DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_USER="$(id -un)" HOME="$FAKE/home" "$@" \
    bash "$repo/converge.d/25-lts-fallback.sh" > "$FAKE/out" 2>&1
}
# same_file A B: same content (cmp is not on a base Arch install).
same_file() { [[ $(sha256sum < "$1") == "$(sha256sum < "$2")" ]]; }
out_has() { grep -q -- "$1" "$FAKE/out"; }
installed() { grep -qx -- "$1" "$FAKE/installed"; }
conf() { printf '%s' "$FAKE/root/boot/limine.conf"; }
lts_entries() { grep -cxF '/Arch Linux (LTS fallback)' "$(conf)" || true; }
backups() { find "$FAKE/root/var/lib/demiarch/backups" -name limine.conf 2>/dev/null | wc -l; }

expected_added() {
  old_limine
  cat <<'EOF'

/Arch Linux (LTS fallback)
    protocol: linux
    path: boot():/vmlinuz-linux-lts
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet
    module_path: boot():/amd-ucode.img
    module_path: boot():/initramfs-linux-lts.img
EOF
}

# ───────────────────────────────────────────────────────────────────────────────────── cases ──
adds_packages_and_entry() {
  fresh
  module || { cat "$FAKE/out"; return 1; }
  installed linux-lts && installed linux-lts-headers || return 1
  grep -q '^pacman -S --needed -- linux-lts linux-lts-headers$' "$FAKE/calls" || return 1
  expected_added > "$FAKE/expected"; same_file "$FAKE/expected" "$(conf)" || { diff <(expected_added) "$(conf)"; return 1; }
  # The old file is backed up, and the stock kernel stays the first entry.
  [[ $(backups) == 1 ]] || return 1
  [[ $(grep -m1 '^/' "$(conf)") == '/Arch Linux' ]]
}

second_run_is_noop() {
  fresh
  module || return 1
  cp "$(conf)" "$FAKE/before"
  : > "$FAKE/calls"
  module || { cat "$FAKE/out"; return 1; }
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 1 ]] || return 1
  [[ $(lts_entries) == 1 ]] || return 1
  ! grep -Eq '^pacman (-S|-R)' "$FAKE/calls" && [[ ! -s $FAKE/out ]]
}

fresh_install_untouched() {
  # What install.sh writes now: both entries already there, both packages installed.
  fresh linux-lts linux-lts-headers
  expected_added > "$(conf)"
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 0 ]] && ! grep -Eq '^pacman (-S|-R)' "$FAKE/calls"
}

renamed_lts_entry_counts() {
  fresh linux-lts linux-lts-headers
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  printf '\n/My fallback\n    protocol: linux\n    path: boot():/vmlinuz-linux-lts\n' >> "$(conf)"
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)" && [[ $(lts_entries) == 0 ]]
}

keeps_custom_entries_and_cmdline() {
  fresh
  printf '\n/Windows\n    protocol: efi\n    path: guid(1234):/EFI/Microsoft/Boot/bootmgfw.efi\n' >> "$(conf)"
  module || return 1
  grep -qx '/Windows' "$(conf)" || return 1
  grep -qx '    path: guid(1234):/EFI/Microsoft/Boot/bootmgfw.efi' "$(conf)" || return 1
  # The custom option quiet is copied to the fallback entry.
  [[ $(grep -cx '    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet' "$(conf)") == 2 ]] || return 1
  # The fallback goes after the custom entry, so the first entry is still the default.
  (( $(grep -nx '/Windows' "$(conf)" | cut -d: -f1) < $(grep -nxF '/Arch Linux (LTS fallback)' "$(conf)" | cut -d: -f1) ))
}

no_trailing_newline() {
  fresh
  printf '%s' "$(old_limine)" > "$(conf)"
  module || return 1
  expected_added > "$FAKE/expected"; same_file "$FAKE/expected" "$(conf)"
}

limine_subdir_config() {
  fresh
  mkdir -p "$FAKE/root/boot/limine"
  mv "$(conf)" "$FAKE/root/boot/limine/limine.conf"
  module || return 1
  [[ ! -e $(conf) ]] && expected_added > "$FAKE/expected"; same_file "$FAKE/expected" "$FAKE/root/boot/limine/limine.conf"
}

non_limine_skipped() {
  fresh
  rm "$(conf)"
  mkdir -p "$FAKE/root/boot/grub" "$FAKE/root/boot/loader/entries"
  echo 'grub config' > "$FAKE/root/boot/grub/grub.cfg"
  echo 'loader config' > "$FAKE/root/boot/loader/loader.conf"
  module || { cat "$FAKE/out"; return 1; }
  out_has 'no Limine config' || return 1
  [[ ! -e $(conf) && ! -e $FAKE/root/boot/limine ]] || return 1
  [[ $(cat "$FAKE/root/boot/grub/grub.cfg") == 'grub config' ]] || return 1
  [[ $(cat "$FAKE/root/boot/loader/loader.conf") == 'loader config' ]] || return 1
  [[ ! -s $FAKE/calls ]] && ! installed linux-lts
}

dry_run_changes_nothing() {
  fresh
  cp "$(conf)" "$FAKE/before"
  module DEMIARCH_DRY_RUN=1 || { cat "$FAKE/out"; return 1; }
  out_has 'would install: linux-lts linux-lts-headers' || return 1
  out_has 'would add /Arch Linux (LTS fallback)' || return 1
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 0 ]] || return 1
  ! grep -Eq '^pacman (-S|-R)' "$FAKE/calls" && ! installed linux-lts || return 1
  # Dry run with everything installed but the entry missing.
  fresh linux-lts linux-lts-headers
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  cp "$(conf)" "$FAKE/before"
  module DEMIARCH_DRY_RUN=1 || return 1
  out_has 'would add /Arch Linux (LTS fallback)' && ! out_has 'would install' || return 1
  same_file "$FAKE/before" "$(conf)"
}

skip_packages_leaves_packages() {
  fresh
  cp "$(conf)" "$FAKE/before"
  module DEMIARCH_SKIP_PACKAGES=1 || return 1
  out_has 'packages left alone (--skip-packages): linux-lts linux-lts-headers' || return 1
  ! grep -Eq '^pacman (-S|-R)' "$FAKE/calls" && same_file "$FAKE/before" "$(conf)" || return 1
  # Already installed by hand: the entry is still added.
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  module DEMIARCH_SKIP_PACKAGES=1 || return 1
  [[ $(lts_entries) == 1 ]]
}

no_entry_without_images() {
  fresh
  cp "$(conf)" "$FAKE/before"
  module FAKE_NO_IMAGES=1 || return 1
  installed linux-lts && out_has 'not in' || return 1
  same_file "$FAKE/before" "$(conf)"
}

failed_install_reported() {
  fresh
  cp "$(conf)" "$FAKE/before"
  local rc=0
  module FAKE_INSTALL_FAILS=1 || rc=$?
  (( rc != 0 )) && out_has 'could not install' && same_file "$FAKE/before" "$(conf)"
}

nvidia_open_becomes_dkms() {
  fresh nvidia-open nvidia-utils
  module DEMIARCH_DRY_RUN=1 || return 1
  out_has 'would install: linux-lts linux-lts-headers nvidia-open-dkms dkms linux-headers' || return 1
  installed nvidia-open || return 1
  module || { cat "$FAKE/out"; return 1; }
  grep -q '^pacman -Rdd --noconfirm -- nvidia-open$' "$FAKE/calls" || return 1
  installed nvidia-open-dkms && installed dkms && installed linux-headers || return 1
  ! installed nvidia-open && [[ $(lts_entries) == 1 ]] || return 1
  : > "$FAKE/calls"
  module || return 1
  ! grep -Eq '^pacman (-S|-R)' "$FAKE/calls"
}

nvidia_dkms_gets_lts_headers_only() {
  fresh nvidia-open-dkms dkms linux-headers
  module || return 1
  grep -q '^pacman -S --needed -- linux-lts linux-lts-headers$' "$FAKE/calls" || return 1
  ! grep -q '^pacman -R' "$FAKE/calls"
}

no_stock_entry_warns() {
  fresh linux-lts linux-lts-headers
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  printf 'timeout: 5\n\n/Other\n    protocol: linux\n    path: boot():/vmlinuz-zen\n    cmdline: rw\n' > "$(conf)"
  cp "$(conf)" "$FAKE/before"
  module || return 1
  out_has 'no Limine entry booting /vmlinuz-linux' && same_file "$FAKE/before" "$(conf)"
}

kernel_options_reach_new_entry() {
  # Through the converge runner: 25 runs before 30, so the new entry gets iommu=pt too.
  fresh
  local rc=0
  env PATH="$stubs:$PATH" HOME="$FAKE/home" USER="$(id -un)" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_SYSROOT="$fixtures/amd-desktop/root" DEMIARCH_VIRT=none DEMIARCH_NO_SUDO=1 \
    NO_COLOR=1 "$repo/bin/demiarch" converge --profile none --skip-configs \
    > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  out_has 'Extra step: 25-lts-fallback' || return 1
  [[ $(lts_entries) == 1 ]] || { cat "$(conf)"; return 1; }
  [[ $(grep -cx '    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet iommu=pt' "$(conf)") == 2 ]] \
    || { cat "$(conf)"; return 1; }
  cp "$(conf)" "$FAKE/before"
  env PATH="$stubs:$PATH" HOME="$FAKE/home" USER="$(id -un)" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_SYSROOT="$fixtures/amd-desktop/root" DEMIARCH_VIRT=none DEMIARCH_NO_SUDO=1 \
    NO_COLOR=1 "$repo/bin/demiarch" converge --profile none --skip-configs \
    > "$FAKE/out" 2>&1 < /dev/null || { cat "$FAKE/out"; return 1; }
  same_file "$FAKE/before" "$(conf)" && [[ $(lts_entries) == 1 ]]
}

module_is_executable() { [[ -x $repo/converge.d/25-lts-fallback.sh ]]; }

check "module is executable, so converge runs it" module_is_executable
check "old Limine install: installs linux-lts and headers, adds the #134 fallback entry" adds_packages_and_entry
check "second run: no rewrite, no backup, no install" second_run_is_noop
check "fresh install with the fallback entry: untouched" fresh_install_untouched
check "an LTS entry under another name counts as present" renamed_lts_entry_counts
check "custom entries and cmdline options are kept, fallback goes last" keeps_custom_entries_and_cmdline
check "config without a trailing newline gets the same entry" no_trailing_newline
check "/boot/limine/limine.conf is updated, /boot/limine.conf is not created" limine_subdir_config
check "non-Limine system (GRUB, systemd-boot): nothing installed or touched" non_limine_skipped
check "dry run: says what it would do and changes nothing" dry_run_changes_nothing
check "--skip-packages: packages left alone, entry added once the kernel is there" skip_packages_leaves_packages
check "no entry while the LTS kernel and initramfs are missing from /boot" no_entry_without_images
check "failed package install: reported, config untouched" failed_install_reported
check "nvidia-open is replaced by nvidia-open-dkms, dkms and linux-headers" nvidia_open_becomes_dkms
check "nvidia-open-dkms already installed: only the LTS packages are added" nvidia_dkms_gets_lts_headers_only
check "no entry booting /vmlinuz-linux: warns and leaves the config alone" no_stock_entry_warns
check "demiarch converge runs the module, and kernel options reach the new entry" kernel_options_reach_new_entry

echo "$passed passed, $failed failed"
(( failed == 0 ))
