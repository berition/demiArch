#!/usr/bin/env bash
# Limine boot entry labels and the Recovery entry on existing installs (issue #395).
# Fresh installs get these entries from install.sh:
#   /dA - Standard   the default linux kernel
#   /dA - Fallback   the linux-lts kernel
#   /dA - Recovery   linux-lts with nomodeset systemd.unit=rescue.target
# This renames the old labels (/Arch Linux and /Arch Linux (LTS fallback)) and adds
# /dA - Recovery after the fallback entry. It runs after 25-lts-fallback.sh, which adds a
# missing fallback entry, and before 30-kernel-options.sh, so a new Recovery entry gets this
# computer's kernel options in the same run.
#
# Only Limine installs are changed. Recovery copies the cmdline and microcode of the fallback
# entry (else the standard entry), so root, rootflags, cryptdevice and custom options stay,
# and adds nomodeset and systemd.unit=rescue.target. rescue.target runs the rescue shell.
# The root account stays locked, so the drop-in and helper installed below make rescue mode
# ask for a normal user login instead, and never open a shell without a password. Other entries (Windows, UEFI, snapshots) and edits
# stay as they are. Recovery is only added once the LTS kernel and its initramfs are in
# /boot. A symlinked config is left alone. The old file is copied to the backup folder, and
# the new one is renamed into place, so limine.conf is never missing. Running again changes
# nothing.
set -euo pipefail
source "$DEMIARCH_ROOT/lib/common.sh"
source "$DEMIARCH_ROOT/lib/packages.sh"

dest=${DEMIARCH_DESTDIR:-}
boot=$dest/boot
dry=${DEMIARCH_DRY_RUN:-}

# put_file SOURCE DEST MODE: DEST gets SOURCE, unless it already matches. A symlink at DEST
# is left alone. The old file is copied to the backup folder and the new one renamed into
# place. Writes as the current user when it can, so a test folder stays removable.
put_file() {
  local source=$1 target=$2 mode=$3 backup tmp
  if [[ -L $target ]]; then
    warn "$target is a symlink, so it is left alone"
    return 0
  fi
  if [[ -f $target ]] && managed_same "$source" "$target"; then return 0; fi
  if [[ -n $dry ]]; then
    echo "would write $target"
    return 0
  fi
  writer install -d "$(dirname "$target")"
  if [[ -f $target ]]; then
    backup=$(managed_backup_path "$target")
    writer install -d "$(dirname "$backup")"
    writer cp -p "$target" "$backup"
  fi
  tmp="$target.demiarch-new.$$"
  writer install -m "$mode" "$source" "$tmp"
  writer mv -f "$tmp" "$target"
  echo "wrote $target"
}

writer() {
  if [[ $EUID -eq 0 || -w ${dest:-/} ]]; then "$@"; else sudo "$@"; fi
}

# ───────────────────────────────────────────────────────── rescue shell for Recovery ──
# rescue.service runs demiarch-rescue-shell, which uses sulogin when root has a password and
# the normal login prompt when root is locked. See tools/demiarch-rescue-shell.
install_rescue() {
  local helper=$dest/usr/local/bin/demiarch-rescue-shell
  local dropin=$dest/etc/systemd/system/rescue.service.d/10-demiarch-rescue.conf
  local conf_tmp
  put_file "$DEMIARCH_ROOT/tools/demiarch-rescue-shell" "$helper" 755
  conf_tmp=$(mktemp)
  printf '%s\n' '[Service]' 'ExecStart=' 'ExecStart=-/usr/local/bin/demiarch-rescue-shell' > "$conf_tmp"
  put_file "$conf_tmp" "$dropin" 644
  rm -f "$conf_tmp"
}

conf=''
skip_labels=0
for candidate in "$boot/limine.conf" "$boot/limine/limine.conf"; do
  if [[ -L $candidate ]]; then
    warn "$candidate is a symlink, so the Limine labels are left alone"
    skip_labels=1
    break
  fi
  if [[ -f $candidate ]]; then conf=$candidate; break; fi
done
if (( skip_labels )); then
  install_rescue
  exit 0
fi
if [[ -z $conf ]]; then
  echo "no Limine config in $boot, so no Limine labels to update"
  exit 0
fi

install_rescue
conf=''
for candidate in "$boot/limine.conf" "$boot/limine/limine.conf"; do
  if [[ -L $candidate ]]; then
    warn "$candidate is a symlink, so the Limine labels are left alone"
    exit 0
  fi
  if [[ -f $candidate ]]; then conf=$candidate; break; fi
done
if [[ -z $conf ]]; then
  echo "no Limine config in $boot, so no Limine labels to update"
  exit 0
fi

images_ready=1
[[ -f $boot/vmlinuz-linux-lts && -f $boot/initramfs-linux-lts.img ]] || images_ready=0

new=$(mktemp)
trap 'rm -f "$new"' EXIT
status=0
awk -v images="$images_ready" '
  function trim(t) { sub(/[[:space:]]+$/, "", t); return t }
  function block_has(b, re,   i) {
    for (i = start[b] + 1; i < start[b + 1]; i++) if (lines[i] ~ re) return 1
    return 0
  }
  { lines[NR] = $0 }
  END {
    n = NR
    count = 0
    start[1] = n + 1
    for (i = 1; i <= n; i++) {
      if (lines[i] ~ /^\//) { count++; start[count] = i; titles[count] = trim(lines[i]) }
    }
    start[count + 1] = n + 1
    if (count == 0) exit 3

    has_standard = 0; has_fallback_title = 0; has_recovery = 0
    for (b = 1; b <= count; b++) {
      if (titles[b] == "/dA - Standard") has_standard = 1
      if (titles[b] == "/dA - Fallback") has_fallback_title = 1
      if (titles[b] == "/dA - Recovery") has_recovery = 1
    }

    standard = 0; fallback = 0; custom_lts = 0
    for (b = 1; b <= count; b++) {
      t = titles[b]
      if (!standard && (t == "/dA - Standard" || (t == "/Arch Linux" && !has_standard))) standard = b
      if (!fallback && (t == "/dA - Fallback" || (t == "/Arch Linux (LTS fallback)" && !has_fallback_title)))
        fallback = b
      if (!custom_lts && t != "/dA - Recovery" && block_has(b, "^[[:space:]]*path:.*vmlinuz-linux-lts[[:space:]]*$"))
        custom_lts = b
    }
    for (b = 1; b <= count && !standard; b++)
      if (block_has(b, "^[[:space:]]*path:.*[/]vmlinuz-linux[[:space:]]*$")) standard = b
    if (!fallback) fallback = custom_lts

    source = fallback ? fallback : standard
    add_recovery = (!has_recovery && images == 1 && source && block_has(source, "^[[:space:]]*cmdline:"))
    if (!fallback) add_recovery = 0

    changed = 0
    for (i = 1; i < start[1]; i++) print lines[i]
    for (b = 1; b <= count; b++) {
      t = titles[b]
      head = lines[start[b]]
      if (t == "/Arch Linux" && !has_standard) { head = "/dA - Standard"; changed = 1 }
      else if (t == "/Arch Linux (LTS fallback)" && !has_fallback_title) { head = "/dA - Fallback"; changed = 1 }
      print head
      last = start[b + 1] - 1
      if (add_recovery && b == fallback) {
        while (last > start[b] && lines[last] ~ /^[[:space:]]*$/) last--
      }
      for (i = start[b] + 1; i <= last; i++) print lines[i]
      if (add_recovery && b == fallback) {
        print ""
        print_recovery(b)
        if (start[b + 1] <= n) print ""
        changed = 1
      }
    }
    exit changed ? 0 : 3
  }
  function print_recovery(b,   i, cmdline, indent, opts, k, words, w, j, has, out) {
    cmdline = ""
    for (i = start[b] + 1; i < start[b + 1]; i++)
      if (cmdline == "" && lines[i] ~ /^[[:space:]]*cmdline:/) cmdline = lines[i]
    indent = cmdline
    sub(/cmdline:.*/, "", indent)
    out = cmdline
    sub(/[[:space:]]+$/, "", out)
    split("nomodeset systemd.unit=rescue.target", opts, " ")
    for (k = 1; k <= 2; k++) {
      has = 0
      split(out, words, /[[:space:]]+/)
      for (j in words) if (words[j] == opts[k]) has = 1
      if (!has) out = out " " opts[k]
    }
    print "/dA - Recovery"
    print indent "protocol: linux"
    print indent "path: boot():/vmlinuz-linux-lts"
    print out
    for (i = start[b] + 1; i < start[b + 1]; i++) {
      if (lines[i] ~ /^[[:space:]]*module_path:/ && lines[i] !~ /initramfs-[^[:space:]\/]*\.img[[:space:]]*$/)
        print lines[i]
    }
    print indent "module_path: boot():/initramfs-linux-lts.img"
  }
' "$conf" > "$new" || status=$?

if (( status == 3 )); then exit 0; fi
if (( status != 0 )); then
  warn "could not update the Limine labels in $conf"
  exit 1
fi

if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
  echo "would update the Limine labels and Recovery entry in $conf"
  exit 0
fi

put_file "$new" "$conf" 644
echo "Limine labels and the Recovery entry are in $conf from the next boot"
