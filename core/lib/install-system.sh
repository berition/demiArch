# shellcheck shell=bash
# Everything from installing the base system to the end. Advanced mode (#562) calls this
# after it has mounted its own partitions at /mnt.
install_system_after_mount() {
# ────────────────────────────────────────────────────────────────────────────────── packages ──
# The mirror list on the live system is copied to the new system by pacstrap.
log "Installing the base system"
# The 32-bit drivers live in multilib, so pacstrap gets a copy of the live system's pacman.conf
# with it switched on, and so does the new system once pacman has written its own.
INSTALL_SNAPSHOT=$(snapshot_target_date "$REPOSITORY_DIRECTORY/core" 2>/dev/null || true)
# pacstrap always gets a temporary copy of pacman.conf: with more parallel downloads, and
# with a hook directory whose 90-mkinitcpio-install.hook replaces the real one, so the
# initramfs is not built here and built again after mkinitcpio.conf is set up. The presets
# and /boot/vmlinuz-* that hook would create are made by mkinitcpio_prepare_kernels later.
PACSTRAP_TMP=$(mktemp -d /tmp/demiarch-pacstrap.XXXXXX)
PACMAN_CONF=$PACSTRAP_TMP/pacman.conf
if [[ -n $INSTALL_SNAPSHOT ]]; then
  snapshot_make_temp_pacman_conf "$INSTALL_SNAPSHOT" "$PACSTRAP_TMP" /etc/pacman.conf
else
  cp /etc/pacman.conf "$PACMAN_CONF"
fi
chmod 0644 "$PACMAN_CONF"   # mktemp creates files as 0600
[[ $HW_LIB32_DRIVERS == yes ]] && pacman_conf_enable_multilib "$PACMAN_CONF"
pacman_conf_parallel_downloads "$PACMAN_CONF"
mkdir -p "$PACSTRAP_TMP/hooks"
cat > "$PACSTRAP_TMP/hooks/90-mkinitcpio-install.hook" <<'HOOK'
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
Description = Holding back the initramfs build until the installer configures it...
When = PostTransaction
Exec = /usr/bin/true
HOOK
chmod 0644 "$PACSTRAP_TMP/hooks/90-mkinitcpio-install.hook"
pacman_conf_add_hookdir "$PACMAN_CONF" "$PACSTRAP_TMP/hooks/"
# A failed pacstrap is tried again up to twice, after clearing unfinished downloads (*.part)
# from the package caches, so a stale .part file cannot make every retry fail with HTTP 416 (#212).
pacstrap_rc=0
# shellcheck disable=SC2153 # set by the caller, not a misspelling
hide_noconfirm_prompts pacstrap -C "$PACMAN_CONF" -K /mnt "${PACKAGES[@]}" || pacstrap_rc=$?
for pacstrap_attempt in 1 2; do
  # Advanced mode never retries on its own; it stops and reports the failure.
  [[ -z ${ADVANCED_INSTALL:-} ]] || break
  (( pacstrap_rc )) || break
  warn "pacstrap failed (exit $pacstrap_rc); clearing unfinished downloads and trying again (retry $pacstrap_attempt of 2)"
  pacman_clear_partial_downloads
  pacstrap_rc=0
  hide_noconfirm_prompts pacstrap -C "$PACMAN_CONF" -K /mnt "${PACKAGES[@]}" || pacstrap_rc=$?
done
if [[ -n ${ADVANCED_INSTALL:-} ]]; then
  (( pacstrap_rc == 0 )) || die "pacstrap failed (exit $pacstrap_rc)"
fi
(( pacstrap_rc == 0 )) || die "pacstrap failed (exit $pacstrap_rc) after 3 attempts"
install_speedup_cleanup
if [[ -n $INSTALL_SNAPSHOT ]]; then
  DEMIARCH_DESTDIR=/mnt snapshot_apply "$INSTALL_SNAPSHOT"
fi
[[ $HW_LIB32_DRIVERS == yes ]] && pacman_conf_enable_multilib /mnt/etc/pacman.conf
# Later package installs in the new system download several packages at once too.
pacman_conf_parallel_downloads /mnt/etc/pacman.conf

# ───────────────────────────────────────────────────────────────────────────────────── fstab ──
shared_esp=0
if [[ ${ADVANCED_INSTALL:-} == 1 && ${ADVANCED_SHARED_ESP:-0} == 1 ]]; then
  shared_esp=1
  # shellcheck source=core/lib/shared-esp.sh
  source "$REPOSITORY_DIRECTORY/core/lib/shared-esp.sh"
  log "Mounting the shared EFI system partition"
  shared_esp_mount /mnt || die "could not set up the shared EFI system partition"
fi

log "Generating fstab"
# genfstab pins each subvolume by id as well as by name. Snapper rollbacks replace @ with a
# subvolume that has a new id, so only the name is kept.
genfstab -U /mnt | sed -E 's/,subvolid=[0-9]+//' >> /mnt/etc/fstab
ADV_KEEP_HOME=''
if [[ -n ${ADVANCED_INSTALL:-} && ( -n ${ADVANCED_HOME_FSTAB:-} || -n ${ADVANCED_SWAP_FSTAB:-} ) ]]; then
  ax_write_system_fstab /mnt/etc/fstab
fi
if [[ -n ${ADVANCED_INSTALL:-} && ${ADVANCED_KEEP_HOME:-} == 1 ]]; then
  ADV_KEEP_HOME=1
fi

# ───────────────────────────────────────────────────────────────────────────────── configure ──
log "Configuring the new system"
wiz_valid_timezone "$DEMIARCH_TIMEZONE" || die "invalid time zone: $DEMIARCH_TIMEZONE"
home_env=()
[[ -z $ADV_KEEP_HOME ]] || home_env=(KEEP_HOME=1)
arch-chroot /mnt env ${home_env[@]+"${home_env[@]}"} \
  H="$DEMIARCH_HOSTNAME" U="$DEMIARCH_USER" FN="${DEMIARCH_FULLNAME:-}" \
  TZ_="$DEMIARCH_TIMEZONE" L="$DEMIARCH_LOCALE" K="$DEMIARCH_KEYMAP" \
  N="$HW_NVIDIA_DRIVER" bash -s <<'CHROOT'
set -euo pipefail

# Time
ln -sf "/usr/share/zoneinfo/$TZ_" /etc/localtime
hwclock --systohc
systemctl enable systemd-timesyncd.service

# Localization
echo "==> Generating locales"
sed -i "s/^#\($L UTF-8\)/\1/" /etc/locale.gen
locale-gen
echo "LANG=$L" > /etc/locale.conf
echo "KEYMAP=$K" > /etc/vconsole.conf

# Network
echo "$H" > /etc/hostname
systemctl enable NetworkManager.service

# Swap on zram, so no swap partition is needed (hibernation is not supported)
cat > /etc/systemd/zram-generator.conf <<'ZRAM'
[zram0]
zram-size = min(ram / 2, 8192)
ZRAM

# Initramfs: the btrfs hook assembles a root made of several devices. With the NVIDIA driver
# the kms hook is removed, so nouveau never loads early and grabs the card. Rebuilt here for
# the keymap as well.
echo "==> Building initramfs"
sed -i '/^HOOKS=/ s/ filesystems/ btrfs filesystems/' /etc/mkinitcpio.conf
[[ -z $N ]] || sed -i '/^HOOKS=/ s/ kms//' /etc/mkinitcpio.conf
# The initramfs is built once, after this setup, by the installer below.

# Users: one account for the person installing, in the wheel group, which may use sudo. The
# account is created here, so the group applies from its first login. Root is locked below.
echo "==> Creating user account"
if [[ ${KEEP_HOME:-} == 1 ]] && { [[ -e /home/$U ]] || [[ -L /home/$U ]]; }; then
  # Reuse this user's existing directory without changing its contents or ownership.
  if [[ -L /home/$U || ! -d /home/$U ]]; then
    echo "error: /home/$U exists but is not a directory; nothing in it was changed" >&2
    exit 1
  fi
  if [[ -n $FN ]]; then
    useradd -M -d "/home/$U" -G wheel -c "$FN" "$U"
  else
    useradd -M -d "/home/$U" -G wheel "$U"
  fi
  existing_uid=$(stat -c '%u' -- "/home/$U")
  new_uid=$(id -u "$U")
  if [[ $existing_uid != "$new_uid" ]]; then
    echo "warning: /home/$U is owned by UID $existing_uid, but $U has UID $new_uid." >&2
    echo "The installer left its ownership unchanged; fix it yourself if needed." >&2
  fi
elif [[ -n $FN ]]; then
  useradd -m -G wheel -c "$FN" "$U"
else
  useradd -m -G wheel "$U"
fi
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/10-wheel
chmod 440 /etc/sudoers.d/10-wheel
CHROOT

# One initramfs build, after mkinitcpio.conf is set up. pacstrap held its own build back.
log "Building initramfs"
if (( shared_esp )); then
  se_presets /mnt 1 || die "could not prepare the kernels on the shared EFI system partition"
else
  mkinitcpio_prepare_kernels /mnt
fi
mkinitcpio_skip_fallback_presets /mnt
mkinitcpio_conf_speedup /mnt/etc/mkinitcpio.conf
arch-chroot /mnt mkinitcpio -P
mkinitcpio_images_present /mnt || die "the initramfs was not built; the new system would not boot"

# ────────────────────────────────────────────────────────────────────────────────── demiarch ──
# The detected hardware, and the toolbox itself, so every demiarch tool works from the first
# boot without the internet.
log "Saving the hardware file and the demiArch toolbox"
install -d /mnt/etc/demiarch
hardware_conf > /mnt/etc/demiarch/hardware.conf
if [[ -n ${DEMIARCH_LOCAL_CONF:-} ]]; then
  install -m 644 "$DEMIARCH_LOCAL_CONF" /mnt/etc/demiarch/local.conf
fi
# The toolbox is root's: demiarch update replaces it as a whole, and nobody else writes it.
install -d /mnt/usr/local/bin
toolbox_copy "$REPOSITORY_DIRECTORY/core" /mnt/usr/local/lib/demiarch
ln -sf ../lib/demiarch/bin/demiarch /mnt/usr/local/bin/demiarch
# What this machine is, for demiarch update and demiarch converge later.
state_args=(
  DEMIARCH_PROFILE="$DEMIARCH_PROFILE"
  DEMIARCH_USER="$DEMIARCH_USER"
  DEMIARCH_SKIP_APPS="$DEMIARCH_SKIP_APPS"
  DEMIARCH_REPO_URL="${DEMIARCH_REPO_URL:-$DEMIARCH_DEFAULT_REPO_URL}"
  DEMIARCH_REF="${DEMIARCH_REF:-$DEMIARCH_DEFAULT_REF}"
)
if [[ -n $INSTALL_CHANNEL ]]; then
  state_args[4]=DEMIARCH_REF="${DEMIARCH_REF:-$INSTALL_CHANNEL}"
  state_args+=(DEMIARCH_CHANNEL="$INSTALL_CHANNEL")
fi
state_args+=(
  DEMIARCH_VERSION="$(tr -d '\n' < "$REPOSITORY_DIRECTORY/core/VERSION")"
  DEMIARCH_RELEASE="${DEMIARCH_RELEASE:-}"
  DEMIARCH_SNAPSHOT="${INSTALL_SNAPSHOT:-}"
  DEMIARCH_MIRRORS="$([[ -n ${INSTALL_SNAPSHOT:-} ]] && echo snapshot || echo live)"
  DEMIARCH_INSTALLED="$(date -Iseconds)"
)
if [[ -v DEMIARCH_EXTRA_APPS && $DEMIARCH_PROFILE != none ]]; then
  state_args+=(DEMIARCH_EXTRA_APPS="$DEMIARCH_EXTRA_APPS")
fi
if [[ $DEMIARCH_PROFILE != none ]]; then
  state_args+=(DEMIARCH_LOCAL_ASSISTANT="$DEMIARCH_LOCAL_ASSISTANT")
fi
state_text "${state_args[@]}" > /mnt/etc/demiarch/state.conf
chmod 644 /mnt/etc/demiarch/state.conf

# ──────────────────────────────────────────────────────────────────────────────── bootloader ──
# Limine on UEFI: copy the EFI binary to the ESP, which is mounted at /boot, and write
# limine.conf at the ESP root, where Limine finds it. A pacman hook redeploys the binary when
# limine updates.
log "Installing the Limine bootloader"
# shellcheck disable=SC2153 # set by the caller, not a misspelling
ROOT_UUID=$(blkid -s UUID -o value "$ROOT")
MICROCODE_LINE=''
# The fallback entry below uses the LTS kernel, for when an update leaves the main kernel
# unable to boot. Limine starts the first entry, so /dA - Standard stays the default.
# The recovery entry boots the LTS kernel into rescue mode (nomodeset, rescue.target).
# rescue.service runs demiarch-rescue-shell, which uses sulogin when root has a password, or
# the password-authenticated user login when root is locked, so no shell opens without a
# password (issue #395).
# AMD processors: the IOMMU in passthrough mode, or the log fills with AMD-Vi
# INVALID_DEVICE_REQUEST every few seconds on some boards. See kernel_cmdline_extra.
KERNEL_EXTRA=$(kernel_cmdline_extra)
[[ -n $HW_MICROCODE ]] && MICROCODE_LINE="    module_path: boot():/${HW_MICROCODE}.img"

if (( shared_esp )); then
  shared_esp_bootloader /mnt || die "could not install Limine on the shared EFI system partition"
  if [[ -n $HW_MICROCODE ]]; then
    MICROCODE_LINE="    module_path: boot():/EFI/demiarch/$HW_MICROCODE.img"
  fi
{
  echo "timeout: 5"
  echo
  echo "/dA - Standard"
  echo "    protocol: linux"
  echo "    path: boot():/EFI/demiarch/vmlinuz-linux"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/EFI/demiarch/initramfs-linux.img"
  echo
  echo "/dA - Fallback"
  echo "    protocol: linux"
  echo "    path: boot():/EFI/demiarch/vmlinuz-linux-lts"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/EFI/demiarch/initramfs-linux-lts.img"
  echo
  echo "/dA - Recovery"
  echo "    protocol: linux"
  echo "    path: boot():/EFI/demiarch/vmlinuz-linux-lts"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA nomodeset systemd.unit=rescue.target"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/EFI/demiarch/initramfs-linux-lts.img"
} > /mnt/boot/EFI/demiarch/limine.conf

else
mkdir -p /mnt/boot/EFI/arch-limine /mnt/boot/EFI/BOOT
cp /mnt/usr/share/limine/BOOTX64.EFI /mnt/boot/EFI/arch-limine/BOOTX64.EFI
cp /mnt/usr/share/limine/BOOTX64.EFI /mnt/boot/EFI/BOOT/BOOTX64.EFI   # fallback path

{
  echo "timeout: 5"
  echo
  echo "/dA - Standard"
  echo "    protocol: linux"
  echo "    path: boot():/vmlinuz-linux"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/initramfs-linux.img"
  echo
  echo "/dA - Fallback"
  echo "    protocol: linux"
  echo "    path: boot():/vmlinuz-linux-lts"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/initramfs-linux-lts.img"
  echo
  echo "/dA - Recovery"
  echo "    protocol: linux"
  echo "    path: boot():/vmlinuz-linux-lts"
  echo "    cmdline: root=UUID=$ROOT_UUID rootflags=subvol=@ rw$KERNEL_EXTRA nomodeset systemd.unit=rescue.target"
  [[ -n $MICROCODE_LINE ]] && echo "$MICROCODE_LINE"
  echo "    module_path: boot():/initramfs-linux-lts.img"
} > /mnt/boot/limine.conf

fi

# Recovery boots rescue.target. The root account is locked below, and sulogin then refuses
# the console, so rescue.service runs demiarch-rescue-shell: sulogin when root has a
# password, otherwise the normal login prompt. Either way a password is asked for.
install -D -m 755 "$REPOSITORY_DIRECTORY/core/tools/demiarch-rescue-shell" /mnt/usr/local/bin/demiarch-rescue-shell
install -d -m 755 /mnt/etc/systemd/system/rescue.service.d
cat > /mnt/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf <<'DROPIN'
[Service]
ExecStart=
ExecStart=-/usr/local/bin/demiarch-rescue-shell
DROPIN
chmod 644 /mnt/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf

# demiArch boots with Limine, but systemd-boot-random-seed.service runs whenever an
# ESP is mounted. Mask it on every Limine install: on a shared ESP, bootctl would
# write /loader/random-seed outside EFI/demiarch.
systemctl --root=/mnt mask systemd-boot-random-seed.service \
  || die "could not mask systemd-boot-random-seed.service"

mkdir -p /mnt/etc/pacman.d/hooks
if (( shared_esp )); then
  # The shared update hooks were installed before the kernels were built.
  shared_esp_register_efi "$BOOT_DISK" "$ESP_PART" \
    || die "could not register a firmware boot entry for the shared EFI system partition; use the firmware boot menu to start the other system"
else

# One hook per copy, since a hook runs a single command.
for place in arch-limine BOOT; do
  cat > "/mnt/etc/pacman.d/hooks/99-limine-${place,,}.hook" <<HOOK
[Trigger]
Operation = Install
Operation = Upgrade
Type = Package
Target = limine

[Action]
Description = Deploying Limine to /boot/EFI/$place after upgrade...
When = PostTransaction
Exec = /usr/bin/cp /usr/share/limine/BOOTX64.EFI /boot/EFI/$place/BOOTX64.EFI
HOOK
  chmod 0644 "/mnt/etc/pacman.d/hooks/99-limine-${place,,}.hook"
done

# Limine does not add itself to the firmware boot menu, so register it. Some firmware ignores
# this, which is why the fallback copy above exists.
efibootmgr --create --disk "$BOOT_DISK" --part "$ESP_PART" \
  --label "Arch Linux Limine Boot Loader" \
  --loader '\EFI\arch-limine\BOOTX64.EFI' --unicode \
  || warn "could not register a firmware boot entry; the fallback path should still boot"
fi

# ────────────────────────────────────────────────────────────────────────────────── password ──
# The chosen password belongs to the new account, which can use sudo. The root account itself
# is locked, so there is only one password to remember.
log "Setting your password"
chpasswd_rc=0
printf '%s:%s\n' "$DEMIARCH_USER" "$DEMIARCH_PASSWORD" \
  | arch-chroot /mnt chpasswd || chpasswd_rc=$?
unset DEMIARCH_PASSWORD
(( chpasswd_rc == 0 )) || exit "$chpasswd_rc"
arch-chroot /mnt passwd -l root >/dev/null

# ─────────────────────────────────────────────────────────────────────────────────── desktop ──
# Packages, services and the Hyprland profile, inside the new system. This is not the live
# ISO: arch-chroot's / is the new system, so demiarch install is allowed there. On the ISO
# itself it still refuses.
if [[ $DEMIARCH_PROFILE != none ]]; then
  log "Installing the desktop"
  # Official packages, plus the vetted AUR packages in packages/aur-vetted.list, which build
  # without a question while their maintainer is the one vetted. Any other AUR package would
  # be asked about, and no AUR switch is passed, so nothing unvetted builds here.
  desktop_env=()
  if [[ -v DEMIARCH_EXTRA_APPS ]]; then desktop_env+=(DEMIARCH_EXTRA_APPS="$DEMIARCH_EXTRA_APPS"); fi
  desktop_env+=(DEMIARCH_LOCAL_ASSISTANT="$DEMIARCH_LOCAL_ASSISTANT")
  [[ $ADV_KEEP_HOME != 1 ]] || desktop_env+=(DEMIARCH_KEPT_HOME="${DEMIARCH_KEPT_HOME:-1}")
  arch-chroot /mnt env \
    "${desktop_env[@]}" \
    DEMIARCH_USER="$DEMIARCH_USER" \
    DEMIARCH_KEYMAP="$DEMIARCH_KEYMAP" \
    DEMIARCH_PROFILE="$DEMIARCH_PROFILE" \
    DEMIARCH_SKIP_APPS="$DEMIARCH_SKIP_APPS" \
    DEMIARCH_VIRT="$HW_VIRTUALIZATION" \
    DEMIARCH_ASSUME_YES=1 \
    /usr/local/bin/demiarch install --profile "$DEMIARCH_PROFILE" --yes
fi

# ────────────────────────────────────────────────────────────────────────────────────── done ──
if [[ ${ADVANCED_INSTALL:-0} == 1 ]] && declare -F ax_mark_completed >/dev/null; then
  ax_mark_completed
  # Remove fresh or reused recovery state while the ESP is still mounted.
  if declare -F ax_forget_state >/dev/null; then
    ax_forget_state || true
  fi
fi

log "Unmounting"
umount -R /mnt

log "All done. Remove the USB stick, then type  reboot  to start your new system."
if (( WIZ_ACTIVE )); then wiz_done; fi
}
