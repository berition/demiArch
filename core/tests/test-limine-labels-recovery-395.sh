#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the Limine labels and the Recovery entry (issue #395):
#   /dA - Standard, /dA - Fallback, /dA - Recovery (linux-lts, nomodeset systemd.unit=rescue.target)
# Fresh install generation comes from the limine.conf block in install.sh; existing installs
# are migrated by converge.d/26-limine-labels.sh, after 25-lts-fallback.sh. No root, no
# network: fake machines in a temporary folder (DEMIARCH_DESTDIR).
#
#   core/tests/test-limine-labels-recovery-395.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_DESTDIR DEMIARCH_DRY_RUN DEMIARCH_SKIP_PACKAGES DEMIARCH_BACKUP_STAMP

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

same_file() { [[ $(sha256sum < "$1") == "$(sha256sum < "$2")" ]]; }
conf() { printf '%s' "$FAKE/root/boot/limine.conf"; }
backups() { find "$FAKE/root/var/lib/demiarch/backups" -name limine.conf 2>/dev/null | wc -l; }
titles() { grep -E '^[[:space:]]*/' "$1" | sed 's/^[[:space:]]*//' | tr '\n' '|'; }

module() {
  env DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_USER="$(id -un)" HOME="$FAKE/home" \
    "$@" bash "$repo/converge.d/26-limine-labels.sh" > "$FAKE/out" 2>&1
}

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root/boot" "$FAKE/home"
  export FAKE
}

old_limine() {
  cat <<'EOF'
timeout: 5

/Arch Linux
    protocol: linux
    path: boot():/vmlinuz-linux
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet cryptdevice=UUID=cccc:crypt
    module_path: boot():/amd-ucode.img
    module_path: boot():/initramfs-linux.img

/Arch Linux (LTS fallback)
    protocol: linux
    path: boot():/vmlinuz-linux-lts
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet cryptdevice=UUID=cccc:crypt
    module_path: boot():/amd-ucode.img
    module_path: boot():/initramfs-linux-lts.img
EOF
}

existing() {
  fresh_machine
  old_limine > "$(conf)"
  touch "$FAKE/root/boot/vmlinuz-linux" "$FAKE/root/boot/initramfs-linux.img" \
    "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
}

# ─────────────────────────────────────────────────────────────────────────── fresh install ──
# Run the block of install.sh that writes limine.conf, with the installer's variables set.
fresh_install_conf() {
  local out=$1 microcode=$2 extra=$3
  local block
  block=$(awk '/^\{$/ { on = 1 } on { print } /^\} > \/mnt\/boot\/limine\.conf$/ { exit }' "$repo/install.sh")
  [[ $block == *'/dA - Recovery'* ]] || return 1
  mkdir -p "$work/mnt/boot"
  ROOT_UUID=aaaa-bbbb KERNEL_EXTRA=$extra MICROCODE_LINE="${microcode:+    module_path: boot():/${microcode}.img}" \
    bash -c "${block//\/mnt\/boot/$work/mnt/boot}" || return 1
  cp "$work/mnt/boot/limine.conf" "$out"
}

fresh_labels_order_and_paths() {
  fresh_install_conf "$work/fresh.conf" amd-ucode ' iommu=pt' || return 1
  [[ $(titles "$work/fresh.conf") == '/dA - Standard|/dA - Fallback|/dA - Recovery|' ]] || { cat "$work/fresh.conf"; return 1; }
  ! grep -q '^/Arch Linux' "$work/fresh.conf" || return 1
  local std fb rec
  std=$(awk '/^\/dA - Standard$/ { on = 1; next } /^\// { on = 0 } on' "$work/fresh.conf")
  fb=$(awk '/^\/dA - Fallback$/ { on = 1; next } /^\// { on = 0 } on' "$work/fresh.conf")
  rec=$(awk '/^\/dA - Recovery$/ { on = 1; next } /^\// { on = 0 } on' "$work/fresh.conf")
  grep -qx '    path: boot():/vmlinuz-linux' <<< "$std" || return 1
  grep -qx '    module_path: boot():/initramfs-linux.img' <<< "$std" || return 1
  grep -qx '    cmdline: root=UUID=aaaa-bbbb rootflags=subvol=@ rw iommu=pt' <<< "$std" || return 1
  grep -qx '    path: boot():/vmlinuz-linux-lts' <<< "$fb" || return 1
  grep -qx '    module_path: boot():/initramfs-linux-lts.img' <<< "$fb" || return 1
  grep -qx '    path: boot():/vmlinuz-linux-lts' <<< "$rec" || return 1
  grep -qx '    module_path: boot():/initramfs-linux-lts.img' <<< "$rec" || return 1
  grep -qx '    module_path: boot():/amd-ucode.img' <<< "$rec" || return 1
  grep -qx '    protocol: linux' <<< "$rec" || return 1
  grep -qx '    cmdline: root=UUID=aaaa-bbbb rootflags=subvol=@ rw iommu=pt nomodeset systemd.unit=rescue.target' <<< "$rec" \
    || { echo "$rec"; return 1; }
  ! grep -Eq '(^| )(quiet|splash)( |$)' <<< "$rec" || return 1
  # The root account stays locked, and nothing turns on a passwordless rescue shell.
  grep -q 'passwd -l root' "$repo/install.sh" || return 1
  ! rg -q 'SYSTEMD_SULOGIN_FORCE=(1|true|yes)' "$repo/install.sh" "$repo/converge.d" "$repo/tools/demiarch-rescue-shell" || return 1
  ! grep -Eq 'init=/bin/(ba)?sh|systemd\.unit=emergency' "$work/fresh.conf"
}

fresh_without_microcode() {
  fresh_install_conf "$work/fresh-intel.conf" '' '' || return 1
  [[ $(titles "$work/fresh-intel.conf") == '/dA - Standard|/dA - Fallback|/dA - Recovery|' ]] || return 1
  ! grep -q ucode "$work/fresh-intel.conf" || return 1
  grep -qx '    cmdline: root=UUID=aaaa-bbbb rootflags=subvol=@ rw nomodeset systemd.unit=rescue.target' "$work/fresh-intel.conf"
}

# ─────────────────────────────────────────────────────────────────────── existing installs ──
migrates_old_labels_and_adds_recovery() {
  existing
  printf '\n/Windows\n    protocol: efi\n    path: guid(1234):/EFI/Microsoft/Boot/bootmgfw.efi\n' >> "$(conf)"
  printf '\n//Snapshots\n    //2026-12-01\n    protocol: linux\n    path: boot():/vmlinuz-linux\n' >> "$(conf)"
  module || { cat "$FAKE/out"; return 1; }
  [[ $(titles "$(conf)") == '/dA - Standard|/dA - Fallback|/dA - Recovery|/Windows|//Snapshots|//2026-12-01|' ]] \
    || { cat "$(conf)"; return 1; }
  grep -qx '    path: guid(1234):/EFI/Microsoft/Boot/bootmgfw.efi' "$(conf)" || return 1
  # root, cryptdevice and the custom quiet option are kept on every entry.
  [[ $(grep -c 'root=UUID=1234-abcd rootflags=subvol=@ rw quiet cryptdevice=UUID=cccc:crypt' "$(conf)") == 3 ]] \
    || { cat "$(conf)"; return 1; }
  grep -qx '    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet cryptdevice=UUID=cccc:crypt nomodeset systemd.unit=rescue.target' "$(conf)" \
    || return 1
  [[ $(grep -cx '    module_path: boot():/amd-ucode.img' "$(conf)") == 3 ]] || return 1
  [[ $(backups) == 1 ]] || return 1
  [[ $(stat -c %a "$(conf)") == 644 ]] || return 1
  [[ -z $(find "$FAKE/root/boot" -name 'limine.conf.demiarch-new.*') ]]
}

second_run_is_noop() {
  existing
  module || return 1
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 1 ]] && [[ ! -s $FAKE/out ]]
}

fresh_install_untouched() {
  fresh_machine
  fresh_install_conf "$(conf)" amd-ucode '' || return 1
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 0 ]]
}

custom_fallback_name_gets_recovery() {
  existing
  sed -i 's#^/Arch Linux (LTS fallback)$#/My fallback#' "$(conf)"
  module || return 1
  [[ $(titles "$(conf)") == '/dA - Standard|/My fallback|/dA - Recovery|' ]] || { cat "$(conf)"; return 1; }
  grep -qx '/My fallback' "$(conf)"
}

no_recovery_without_lts_images() {
  existing
  rm "$FAKE/root/boot/vmlinuz-linux-lts"
  module || return 1
  # Labels are still renamed; Recovery waits until the LTS kernel is there.
  [[ $(titles "$(conf)") == '/dA - Standard|/dA - Fallback|' ]] || { cat "$(conf)"; return 1; }
  touch "$FAKE/root/boot/vmlinuz-linux-lts"
  module || return 1
  [[ $(titles "$(conf)") == '/dA - Standard|/dA - Fallback|/dA - Recovery|' ]]
}

recovery_alone_does_not_hide_missing_fallback() {
  # Only Standard and Recovery: 25-lts-fallback.sh must still add the fallback entry.
  fresh_machine
  cat > "$(conf)" <<'EOF'
timeout: 5

/dA - Standard
    protocol: linux
    path: boot():/vmlinuz-linux
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw

/dA - Recovery
    protocol: linux
    path: boot():/vmlinuz-linux-lts
    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw nomodeset systemd.unit=rescue.target
    module_path: boot():/initramfs-linux-lts.img
EOF
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  printf '#!/bin/sh\nexit 0\n' > "$work/pacman"
  chmod +x "$work/pacman"
  mkdir -p "$work/stubs"
  cp "$work/pacman" "$work/stubs/pacman"
  printf '#!/bin/sh\nexec "$@"\n' > "$work/stubs/sudo"
  chmod +x "$work/stubs/sudo"
  env PATH="$work/stubs:$PATH" DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_USER="$(id -un)" HOME="$FAKE/home" bash "$repo/converge.d/25-lts-fallback.sh" > "$FAKE/out" 2>&1 || { cat "$FAKE/out"; return 1; }
  grep -qxF '/dA - Fallback' "$(conf)" || { cat "$(conf)"; cat "$FAKE/out"; return 1; }
  module || return 1
  [[ $(grep -cxF '/dA - Recovery' "$(conf)") == 1 ]] && [[ $(grep -cxF '/dA - Fallback' "$(conf)") == 1 ]]
}

symlink_is_left_alone() {
  existing
  mv "$(conf)" "$FAKE/root/boot/limine.real"
  ln -s limine.real "$(conf)"
  cp "$FAKE/root/boot/limine.real" "$FAKE/before"
  module || return 1
  [[ -L $(conf) ]] || return 1
  same_file "$FAKE/before" "$FAKE/root/boot/limine.real" || return 1
  grep -q 'symlink' "$FAKE/out" && [[ $(backups) == 0 ]]
}

subdir_config() {
  existing
  mkdir -p "$FAKE/root/boot/limine"
  mv "$(conf)" "$FAKE/root/boot/limine/limine.conf"
  module || return 1
  [[ ! -e $(conf) ]] || return 1
  [[ $(titles "$FAKE/root/boot/limine/limine.conf") == '/dA - Standard|/dA - Fallback|/dA - Recovery|' ]]
}

non_limine_skipped() {
  fresh_machine
  mkdir -p "$FAKE/root/boot/grub"
  echo 'grub config' > "$FAKE/root/boot/grub/grub.cfg"
  module || return 1
  grep -q 'no Limine config' "$FAKE/out" && [[ ! -e $(conf) ]] \
    && [[ $(cat "$FAKE/root/boot/grub/grub.cfg") == 'grub config' ]]
}

dry_run_changes_nothing() {
  existing
  cp "$(conf)" "$FAKE/before"
  module DEMIARCH_DRY_RUN=1 || return 1
  grep -q 'would update the Limine labels' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  same_file "$FAKE/before" "$(conf)" && [[ $(backups) == 0 ]]
}

no_trailing_newline() {
  existing
  printf '%s' "$(old_limine)" > "$(conf)"
  module || return 1
  [[ $(titles "$(conf)") == '/dA - Standard|/dA - Fallback|/dA - Recovery|' ]] || return 1
  [[ $(grep -c '^/dA - Recovery$' "$(conf)") == 1 ]]
}

both_old_and_new_titles_kept() {
  existing
  printf '\n/dA - Standard\n    protocol: linux\n    path: boot():/vmlinuz-linux\n    cmdline: rw\n' >> "$(conf)"
  module || return 1
  grep -qx '/Arch Linux' "$(conf)" && [[ $(grep -cx '/dA - Standard' "$(conf)") == 1 ]]
}

module_is_executable() { [[ -x $repo/converge.d/26-limine-labels.sh ]]; }

registered() { grep -qx '  test-limine-labels-recovery-395' "$repo/tests/run-all.sh"; }

check "module is executable, so converge runs it" module_is_executable
check "the test is registered in run-all.sh" registered
check "fresh install: dA - Standard, Fallback, Recovery in order, with paths and Recovery cmdline" fresh_labels_order_and_paths
check "fresh install without microcode or extra options" fresh_without_microcode
check "existing install: old labels renamed, Recovery added, Windows, snapshots, cryptdevice kept" migrates_old_labels_and_adds_recovery
check "second run: no rewrite and no backup" second_run_is_noop
check "fresh install config: untouched" fresh_install_untouched
check "fallback entry under another name still gets Recovery after it" custom_fallback_name_gets_recovery
check "no Recovery until the LTS kernel is in /boot, labels still renamed" no_recovery_without_lts_images
check "a Recovery entry alone does not stop 25-lts-fallback.sh adding the fallback" recovery_alone_does_not_hide_missing_fallback
check "symlinked limine.conf is left alone" symlink_is_left_alone
check "/boot/limine/limine.conf is updated, /boot/limine.conf is not created" subdir_config
check "non-Limine system: nothing touched" non_limine_skipped
check "dry run: says what it would do and changes nothing" dry_run_changes_nothing
check "config without a trailing newline" no_trailing_newline
check "old and new standard titles together: the old one is not renamed into a duplicate" both_old_and_new_titles_kept


# ─────────────────────────────────────────────────────────────────────────── rescue shell ──
helper=$repo/tools/demiarch-rescue-shell
dropin_text() { printf '%s\n' '[Service]' 'ExecStart=' 'ExecStart=-/usr/local/bin/demiarch-rescue-shell'; }

# run_helper SHADOW_LINE: run the helper with a mock shadow, login and sulogin shell.
run_helper() {
  local dir=$work/rescue.$RANDOM$RANDOM
  mkdir -p "$dir"
  # shellcheck disable=SC2016  # literal shadow hash, no expansion intended
  printf 'root:%s:19000:0:99999:7:::\nuser:$6$abc$def:19000::::::\n' "$1" > "$dir/shadow"
  printf '#!/bin/sh\necho "sulogin-shell $*"\n' > "$dir/sulogin-shell"
  printf '#!/bin/sh\necho login\n' > "$dir/login"
  chmod +x "$dir/sulogin-shell" "$dir/login"
  DEMIARCH_SHADOW="$dir/shadow" DEMIARCH_SULOGIN_SHELL="$dir/sulogin-shell" DEMIARCH_LOGIN="$dir/login" \
    bash "$helper" 2>&1
}

locked_root_uses_login() {
  local line out
  # shellcheck disable=SC2016  # literal shadow hash, no expansion intended
  for line in '!$6$abc$def' '!' '*' ''; do
    out=$(run_helper "$line") || return 1
    grep -qx 'login' <<< "$out" || { echo "$out"; return 1; }
    grep -q 'sulogin-shell' <<< "$out" && return 1
    grep -q 'Root account is locked; sign in with your user account and use sudo.' <<< "$out" || return 1
  done
  # An unreadable shadow file also falls back to the password login.
  printf '#!/bin/sh\necho login\n' > "$work/mock-login"; chmod +x "$work/mock-login"
  out=$(DEMIARCH_SHADOW=$work/missing-shadow DEMIARCH_LOGIN=$work/mock-login bash "$helper" 2>/dev/null) || return 1
  grep -qx 'login' <<< "$out" || return 1
  ! grep -q 'SYSTEMD_SULOGIN_FORCE' "$helper" || return 1
  ! grep -Eq 'exec /(bin|usr/bin)/(ba)?sh' "$helper"
}

unlocked_root_uses_sulogin() {
  local out
  # shellcheck disable=SC2016  # literal shadow hash, no expansion intended
  out=$(run_helper '$6$saltsalt$hashhash') || return 1
  grep -qx 'sulogin-shell rescue' <<< "$out" || { echo "$out"; return 1; }
  ! grep -qx 'login' <<< "$out"
}

converge_installs_rescue() {
  existing
  module || { cat "$FAKE/out"; return 1; }
  cmp -s "$helper" "$FAKE/root/usr/local/bin/demiarch-rescue-shell" || return 1
  [[ -x $FAKE/root/usr/local/bin/demiarch-rescue-shell ]] || return 1
  dropin_text > "$FAKE/dropin"
  same_file "$FAKE/dropin" "$FAKE/root/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf" || return 1
  # Already migrated labels, missing rescue files: still installed.
  rm -rf "$FAKE/root/usr/local/bin/demiarch-rescue-shell" "$FAKE/root/etc/systemd"
  module || return 1
  [[ -x $FAKE/root/usr/local/bin/demiarch-rescue-shell ]] \
    && same_file "$FAKE/dropin" "$FAKE/root/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf"
}

converge_dry_run_skips_rescue() {
  existing
  module DEMIARCH_DRY_RUN=1 || return 1
  [[ ! -e $FAKE/root/usr/local/bin/demiarch-rescue-shell ]] \
    && [[ ! -e $FAKE/root/etc/systemd/system/rescue.service.d ]] \
    && grep -q 'would write' "$FAKE/out"
}

rescue_symlink_left_alone() {
  existing
  mkdir -p "$FAKE/root/usr/local/bin"
  echo elsewhere > "$FAKE/elsewhere"
  ln -s "$FAKE/elsewhere" "$FAKE/root/usr/local/bin/demiarch-rescue-shell"
  module || return 1
  [[ -L $FAKE/root/usr/local/bin/demiarch-rescue-shell ]] && [[ $(cat "$FAKE/elsewhere") == elsewhere ]]
}

fresh_install_has_rescue() {
  # shellcheck disable=SC2016  # literal installer text
  grep -q 'install -D -m 755 "$REPOSITORY_DIRECTORY/core/tools/demiarch-rescue-shell" /mnt/usr/local/bin/demiarch-rescue-shell' "$repo/install.sh" \
    || return 1
  grep -q 'ExecStart=-/usr/local/bin/demiarch-rescue-shell' "$repo/install.sh" || return 1
  grep -q '/mnt/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf' "$repo/install.sh" || return 1
  grep -q 'passwd -l root' "$repo/install.sh"
}

recovery_flags_not_duplicated() {
  existing
  sed -i 's/ rw quiet/ rw quiet nomodeset/' "$(conf)"
  module || return 1
  module || return 1
  local rec
  rec=$(awk '/^\/dA - Recovery$/ { on = 1; next } /^\// { on = 0 } on && /cmdline:/' "$(conf)")
  [[ $(grep -o 'nomodeset' <<< "$rec" | wc -l) == 1 ]] || { echo "$rec"; return 1; }
  [[ $(grep -o 'systemd.unit=rescue.target' <<< "$rec" | wc -l) == 1 ]] || return 1
  [[ $(grep -cx '/dA - Recovery' "$(conf)") == 1 ]]
}

check "locked root (!, *, empty): rescue helper runs the password login, never a bare shell" locked_root_uses_login
check "root with a usable password: rescue helper runs systemd-sulogin-shell rescue" unlocked_root_uses_sulogin
check "converge installs the rescue helper and drop-in, also when labels are already migrated" converge_installs_rescue
check "converge --dry-run does not install the rescue helper or drop-in" converge_dry_run_skips_rescue
check "a symlinked rescue helper is left alone" rescue_symlink_left_alone
check "fresh install writes the rescue helper and drop-in, and still locks root" fresh_install_has_rescue
check "Recovery flags are not duplicated on re-run" recovery_flags_not_duplicated


# ───────────────────────────────────────────────────────────── Limine sub-entries ──
# recovery_block: the /dA - Recovery entry and anything until the next top-level entry.
recovery_block() {
  awk '/^\/dA - Recovery$/ { on = 1; print; next } /^\/[^\/]/ { on = 0 } on' "$(conf)"
}
line_of() { grep -nxF -- "$1" "$(conf)" | head -1 | cut -d: -f1; }

snapshots_under_fallback() {
  local old_title=$1
  existing
  sed -i "s#^/Arch Linux (LTS fallback)\$#$old_title#" "$(conf)"
  cat >> "$(conf)" <<'EOF'
//Snapshots
    protocol: linux
    path: boot():/snap/vmlinuz-linux-lts
    cmdline: root=UUID=snap rootflags=subvol=@snapshots rw
    module_path: boot():/snap-ucode.img
///snap1
    cmdline: root=UUID=snap rw snapshot=1

/Windows
    protocol: efi
    path: guid(1234):/EFI/Microsoft/Boot/bootmgfw.efi
EOF
  module || { cat "$FAKE/out"; return 1; }
  # Snapshots stay under Fallback; Recovery comes after the whole sub-tree, before Windows.
  (( $(line_of '/dA - Fallback') < $(line_of '//Snapshots') )) || { cat "$(conf)"; return 1; }
  (( $(line_of '///snap1') < $(line_of '/dA - Recovery') )) || { cat "$(conf)"; return 1; }
  (( $(line_of '/dA - Recovery') < $(line_of '/Windows') )) || { cat "$(conf)"; return 1; }
  local rec
  rec=$(recovery_block)
  grep -qx '    cmdline: root=UUID=1234-abcd rootflags=subvol=@ rw quiet cryptdevice=UUID=cccc:crypt nomodeset systemd.unit=rescue.target' <<< "$rec" \
    || { cat "$(conf)"; return 1; }
  ! grep -q 'snap' <<< "$rec" || { cat "$(conf)"; return 1; }
  ! grep -Eq '^[[:space:]]*/' <<< "$(tail -n +2 <<< "$rec")" || { cat "$(conf)"; return 1; }
  grep -qx '    module_path: boot():/amd-ucode.img' <<< "$rec" || return 1
  [[ $(grep -cx '/dA - Recovery' "$(conf)") == 1 ]] || return 1
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)"
}

snapshots_under_new_fallback() { snapshots_under_fallback '/dA - Fallback'; }
snapshots_under_old_fallback() { snapshots_under_fallback '/Arch Linux (LTS fallback)'; }

fallback_as_subentry() {
  fresh_machine
  cat > "$(conf)" <<'EOF'
timeout: 5

/dA - Standard
    protocol: linux
    path: boot():/vmlinuz-linux
    cmdline: root=UUID=1234-abcd rw

/Other kernels
//dA - Fallback
    protocol: linux
    path: boot():/vmlinuz-linux-lts
    cmdline: root=UUID=1234-abcd rw fallback=1
    module_path: boot():/ucode.img
    module_path: boot():/initramfs-linux-lts.img
///fallback child
    cmdline: root=UUID=child rw
//Sibling
    protocol: linux
    path: boot():/vmlinuz-linux-lts
    cmdline: root=UUID=sibling rw
    module_path: boot():/sibling.img

/Windows
    protocol: efi
EOF
  touch "$FAKE/root/boot/vmlinuz-linux-lts" "$FAKE/root/boot/initramfs-linux-lts.img"
  module || { cat "$FAKE/out"; return 1; }
  # Recovery is a top-level entry after the parent's whole sub-tree, before Windows.
  (( $(line_of '//Sibling') < $(line_of '/dA - Recovery') )) || { cat "$(conf)"; return 1; }
  (( $(line_of '/dA - Recovery') < $(line_of '/Windows') )) || { cat "$(conf)"; return 1; }
  (( $(line_of '//dA - Fallback') < $(line_of '///fallback child') )) || return 1
  (( $(line_of '///fallback child') < $(line_of '//Sibling') )) || return 1
  local rec
  rec=$(recovery_block)
  grep -qx '    cmdline: root=UUID=1234-abcd rw fallback=1 nomodeset systemd.unit=rescue.target' <<< "$rec" \
    || { cat "$(conf)"; return 1; }
  grep -qx '    module_path: boot():/ucode.img' <<< "$rec" || return 1
  ! grep -Eq 'child|sibling' <<< "$rec" || { cat "$(conf)"; return 1; }
  ! grep -Eq '^[[:space:]]*/' <<< "$(tail -n +2 <<< "$rec")" || { cat "$(conf)"; return 1; }
  cp "$(conf)" "$FAKE/before"
  module || return 1
  same_file "$FAKE/before" "$(conf)"
}

check "//Snapshots under /dA - Fallback: Recovery goes after the whole sub-tree, with Fallback's own cmdline" snapshots_under_new_fallback
check "//Snapshots under /Arch Linux (LTS fallback): renamed, Recovery after the whole sub-tree" snapshots_under_old_fallback
check "Fallback as a // sub-entry: Recovery goes after the parent top-level entry's sub-tree" fallback_as_subentry

echo "$passed passed, $failed failed"
(( failed == 0 ))
