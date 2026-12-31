# shellcheck shell=bash
# Installing beside another system on an existing EFI system partition.
# shellcheck source=core/tools/demiarch-shared-esp
source "$REPOSITORY_DIRECTORY/core/tools/demiarch-shared-esp"

shared_esp_pacman_conf() {
  local file=$1 tmp
  if grep -qxF 'NoExtract = boot/*' "$file"; then return 0; fi
  tmp=$(mktemp) || return 1
  if ! awk '
      {
        print
        if (!done && /^[[:space:]]*\[options\][[:space:]]*(#.*)?$/) {
          print "NoExtract = boot/*"
          print "NoUpgrade = boot/*"
          done=1
        }
      }
      END { if (!done) exit 1 }' "$file" > "$tmp"; then
    rm -f "$tmp"
    return 1
  fi
  cat "$tmp" > "$file" || { rm -f "$tmp"; return 1; }
  rm -f "$tmp"
}

shared_esp_hooks() {
  local root=$1 template=$1/usr/share/libalpm/hooks/90-mkinitcpio-install.hook hook
  mkdir -p "$root/etc/pacman.d/hooks" "$root/usr/local/sbin" "$root/etc/demiarch" || return 1
  install -m 755 "$REPOSITORY_DIRECTORY/core/tools/demiarch-shared-esp" \
    "$root/usr/local/sbin/demiarch-shared-esp" || return 1

  # The kernel's pkgbase exists only after extraction. Run before the stock
  # 90-mkinitcpio-install.hook, which then uses these presets.
  hook=$root/etc/pacman.d/hooks/80-demiarch-shared-esp.hook
  {
    if [[ -f $template ]]; then
      sed -n '/^\[Action\]/q; p' "$template"
    fi
    cat <<'HOOK'
[Trigger]
Type = Path
Operation = Install
Operation = Upgrade
Target = usr/lib/modules/*/vmlinuz

[Trigger]
Type = Package
Operation = Install
Operation = Upgrade
Target = mkinitcpio
Target = mkinitcpio-git

[Action]
Description = Preparing kernel presets for the shared EFI system partition...
When = PostTransaction
Exec = /usr/local/sbin/demiarch-shared-esp presets
HOOK
  } > "$hook" || return 1

  cat > "$root/etc/pacman.d/hooks/99-demiarch-shared-ucode.hook" <<'HOOK'
[Trigger]
Type = Package
Operation = Install
Operation = Upgrade
Target = amd-ucode
Target = intel-ucode

[Action]
Description = Updating microcode on the shared EFI system partition...
When = PostTransaction
Exec = /usr/local/sbin/demiarch-shared-esp microcode
NeedsTargets
HOOK

  cat > "$root/etc/pacman.d/hooks/99-limine-demiarch.hook" <<'HOOK'
[Trigger]
Operation = Install
Operation = Upgrade
Type = Package
Target = limine

[Action]
Description = Deploying Limine to /boot/EFI/demiarch after upgrade...
When = PostTransaction
Exec = /usr/local/sbin/demiarch-shared-esp limine
HOOK
  chmod 0644 "$hook" "$root/etc/pacman.d/hooks/99-demiarch-shared-ucode.hook" \
    "$root/etc/pacman.d/hooks/99-limine-demiarch.hook" || return 1
  printf 'EFI/demiarch\n' > "$root/etc/demiarch/shared-esp" || return 1
  chmod 0644 "$root/etc/demiarch/shared-esp"
}

# Create the directory only on first installation; never reuse an existing one.
shared_esp_populate() {
  local root=$1 source_dir=$2 entry pkg
  if [[ -L $root/boot || ! -d $root/boot ]]; then
    se_error "$root/boot is not a directory"
    return 1
  fi
  if [[ ! -e $root/boot/EFI && ! -L $root/boot/EFI ]]; then
    # PR6a also accepts an ESP that has no EFI directory.
    mkdir -- "$root/boot/EFI" || return 1
  fi
  if [[ -L $root/boot/EFI || ! -d $root/boot/EFI ]]; then
    se_error "the EFI directory on the shared partition cannot be used"
    return 1
  fi
  for entry in "$root"/boot/EFI/* "$root"/boot/EFI/.[!.]* "$root"/boot/EFI/..?*; do
    [[ -e $entry || -L $entry ]] || continue
        if [[ $(basename -- "$entry" | LC_ALL=C tr '[:upper:]' '[:lower:]') == demiarch ]]; then
      se_error "EFI/demiarch already exists; it was not changed"
      return 1
    fi
  done
  mkdir -- "$root/boot/EFI/demiarch" || return 1
  for pkg in amd-ucode intel-ucode; do
    if [[ -f $source_dir/$pkg.img ]]; then
      se_copy "$root" "$source_dir/$pkg.img" "$pkg.img" || return 1
    elif [[ -n ${HW_MICROCODE:-} && $pkg == "$HW_MICROCODE" ]]; then
      se_error "microcode $pkg.img is missing"
      return 1
    fi
  done
}

shared_esp_mount() {
  local root=$1 tmp pkg uuid partuuid
  tmp=$(mktemp -d) || return 1
  # Before the ESP is mounted, /mnt/boot is on the new root filesystem.
  for pkg in amd-ucode intel-ucode; do
    if [[ -f $root/boot/$pkg.img ]]; then
      cp -- "$root/boot/$pkg.img" "$tmp/$pkg.img" || { rm -rf -- "$tmp"; return 1; }
    fi
  done
  if ! shared_esp_pacman_conf "$root/etc/pacman.conf"; then
    rm -rf -- "$tmp"
    se_error "cannot configure pacman for the shared EFI system partition"
    return 1
  fi
  if ! ad_check_shared_esp "$ESP" >/dev/null; then
    rm -rf -- "$tmp"
    se_error "cannot share $ESP: $AD_SHARED_REASON"
    return 1
  fi
  uuid=$(blkid -s UUID -o value "$ESP") || uuid=''
  partuuid=$(lsblk -dno PARTUUID "$ESP") || partuuid=''
  if [[ -z $uuid || $uuid != "${AD_PLAN[/boot.fsuuid]:-}" ||
        ${partuuid^^} != "${AD_PLAN[/boot.partuuid]:-}" ]]; then
    rm -rf -- "$tmp"
    se_error "the shared EFI system partition $ESP changed"
    return 1
  fi
  mkdir -p -- "$root/boot" || { rm -rf -- "$tmp"; return 1; }
  mount -t vfat -o rw,noatime -- "$ESP" "$root/boot" || { rm -rf -- "$tmp"; return 1; }
  AX_MOUNTS+=("$root/boot")
  if ! shared_esp_populate "$root" "$tmp"; then
    rm -rf -- "$tmp"
    return 1
  fi
  rm -rf -- "$tmp"
  shared_esp_hooks "$root" || return 1
  se_presets "$root" 1
}

shared_esp_bootloader() {
  local root=$1
  se_copy "$root" "$root/usr/share/limine/BOOTX64.EFI" BOOTX64.EFI || return 1
  se_check "$root"
}

shared_esp_order() {
  awk '/^BootOrder:/ { sub(/^BootOrder:[[:space:]]*/, ""); gsub(/[[:space:]]/, ""); print toupper($0); exit }' <<< "$1"
}

# Keep every previous BootOrder entry. The new entry may remain first.
shared_esp_register_efi() {
  local disk=$1 part=$2 before after old now result='' rc=0
  before=$(LC_ALL=C efibootmgr) || { se_error "cannot read the existing firmware boot order"; return 1; }
  old=$(shared_esp_order "$before")
  efibootmgr --create --disk "$disk" --part "$part" \
    --label "Arch Linux Limine Boot Loader" \
    --loader '\EFI\demiarch\BOOTX64.EFI' --unicode || rc=$?
  after=$(LC_ALL=C efibootmgr) || { se_error "cannot read the firmware boot order after adding demiArch"; return 1; }
  now=$(shared_esp_order "$after")
  result=$(printf '%s\n%s\n' "$now" "$old" | awk '
    NR == 1 { now=$0; next }
    NR == 2 { old=$0 }
    END {
      n=split(now, a, ","); m=split(old, b, ",")
      for (i=1; i<=n; i++) if (a[i] != "") { out=out (out == "" ? "" : ",") a[i]; seen[a[i]]=1 }
      for (i=1; i<=m; i++) if (b[i] != "" && !(b[i] in seen)) { out=out (out == "" ? "" : ",") b[i]; seen[b[i]]=1 }
      print out
    }')
  if [[ $result != "$now" ]]; then
    efibootmgr --bootorder "$result" >/dev/null || {
      se_error "cannot restore the previous firmware boot order: $old"
      return 1
    }
    after=$(LC_ALL=C efibootmgr) || return 1
    now=$(shared_esp_order "$after")
    [[ $now == "$result" ]] || { se_error "the previous firmware boot order was not restored"; return 1; }
  fi
  return "$rc"
}
