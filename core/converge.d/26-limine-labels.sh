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
images=$boot
limine_path=
limine_candidates=("$boot/limine.conf" "$boot/limine/limine.conf")
if [[ -e $dest/etc/demiarch/shared-esp ]]; then
  images=$boot/EFI/demiarch
  limine_path=/EFI/demiarch
  limine_candidates=("$images/limine.conf")
fi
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

# demiArch boots with Limine, but systemd-boot-random-seed.service runs whenever an
# ESP is mounted. Mask it on every Limine install: on a shared ESP, bootctl would
# write /loader/random-seed outside EFI/demiarch. A link to /dev/null is the mask
# that systemctl mask creates.
mask_boot_random_seed() {
  local unit=$dest/etc/systemd/system/systemd-boot-random-seed.service
  if [[ -L $unit && $(readlink -- "$unit") == /dev/null ]]; then return 0; fi
  if [[ -e $unit || -L $unit ]]; then
    die "$unit already exists and is not masked; remove or rename it before converging"
  fi
  if [[ -n $dry ]]; then
    echo "would mask systemd-boot-random-seed.service"
    return 0
  fi
  mkdir -p -- "$dest/etc/systemd/system"
  ln -s -- /dev/null "$unit"
  echo "masked systemd-boot-random-seed.service from the next boot"
}

conf=''
skip_labels=0
if [[ -n $limine_path && ( -L $boot/EFI || -L $images ) ]]; then
  warn "the shared EFI directory is a symbolic link, so the Limine labels are left alone"
  skip_labels=1
fi
for candidate in "${limine_candidates[@]}"; do
  if [[ -L $candidate ]]; then
    warn "$candidate is a symlink, so the Limine labels are left alone"
    skip_labels=1
    break
  fi
  if [[ -f $candidate ]]; then conf=$candidate; break; fi
done
if (( skip_labels )); then
  mask_boot_random_seed
  install_rescue
  exit 0
fi
if [[ -z $conf ]]; then
  echo "no Limine config in $boot, so no Limine labels to update"
  exit 0
fi

mask_boot_random_seed
install_rescue
conf=''
for candidate in "${limine_candidates[@]}"; do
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
[[ -f $images/vmlinuz-linux-lts && -f $images/initramfs-linux-lts.img ]] || images_ready=0

new=$(mktemp)
trap 'rm -f "$new"' EXIT
status=0
awk -v images="$images_ready" -v shared="$limine_path" '
  function trim(t) { sub(/^[[:space:]]+/, "", t); sub(/[[:space:]]+$/, "", t); return t }
  # Header lines: optional indent, then one or more slashes. Depth is the slash count.
  function is_header(line) { return line ~ /^[[:space:]]*\// }
  function depth(line,   t) { t = line; sub(/^[[:space:]]*/, "", t); match(t, /^\/+/); return RLENGTH }
  function name_of(line,   t) { t = trim(line); sub(/^\/+/, "", t); return trim(t) }
  function prefix_of(line,   t, ind) { ind = line; sub(/[^[:space:]].*$/, "", ind); t = line; sub(/^[[:space:]]*/, "", t); match(t, /^\/+/); return ind substr(t, 1, RLENGTH) }
  # own_end(e): last line of entry e before any following header (child, sibling or next entry).
  function own_end(e) { return (e < entries ? hstart[e + 1] : n + 1) - 1 }
  function own_has(e, re,   i) {
    for (i = hstart[e] + 1; i <= own_end(e); i++) if (lines[i] ~ re) return 1
    return 0
  }
  function top_of(e,   k) {
    for (k = e; k >= 1; k--) if (hdepth[k] == 1) return k
    return 0
  }
  { lines[NR] = $0 }
  END {
    n = NR
    entries = 0; count = 0
    for (i = 1; i <= n; i++) {
      if (!is_header(lines[i])) continue
      entries++; hstart[entries] = i; hdepth[entries] = depth(lines[i]); hname[entries] = name_of(lines[i])
      if (hdepth[entries] == 1) { count++; tstart[count] = i; tend_entry[count] = entries }
    }
    if (entries == 0) exit 3
    # Top-level block c runs from its header to the line before the next top-level header.
    for (c = 1; c <= count; c++) tnext[c] = (c < count ? tstart[c + 1] : n + 1)

    has_standard = 0; has_fallback_title = 0; has_recovery = 0
    for (e = 1; e <= entries; e++) {
      if (hname[e] == "dA - Standard") has_standard = 1
      if (hname[e] == "dA - Fallback") has_fallback_title = 1
      if (hname[e] == "dA - Recovery") has_recovery = 1
    }

    standard = 0; fallback = 0; custom_lts = 0
    for (e = 1; e <= entries; e++) {
      nm = hname[e]
      if (!standard && (nm == "dA - Standard" || (nm == "Arch Linux" && !has_standard))) standard = e
      if (!fallback && (nm == "dA - Fallback" || (nm == "Arch Linux (LTS fallback)" && !has_fallback_title)))
        fallback = e
      if (!custom_lts && nm != "dA - Recovery" && own_has(e, "^[[:space:]]*path:.*vmlinuz-linux-lts[[:space:]]*$"))
        custom_lts = e
    }
    for (e = 1; e <= entries && !standard; e++)
      if (own_has(e, "^[[:space:]]*path:.*[/]vmlinuz-linux[[:space:]]*$")) standard = e
    if (!fallback) fallback = custom_lts

    add_recovery = (!has_recovery && images == 1 && fallback && own_has(fallback, "^[[:space:]]*cmdline:"))
    insert_after = 0
    if (add_recovery) {
      parent = top_of(fallback)
      if (!parent) add_recovery = 0
      else for (c = 1; c <= count; c++) if (tend_entry[c] == parent) insert_after = c
    }

    changed = 0
    first = (count ? tstart[1] : n + 1)
    for (i = 1; i < first; i++) print lines[i]
    for (c = 1; c <= count; c++) {
      # Print the top-level block, renaming known labels at any depth.
      last = tnext[c] - 1
      if (add_recovery && c == insert_after)
        while (last > tstart[c] && lines[last] ~ /^[[:space:]]*$/) last--
      for (i = tstart[c]; i <= last; i++) {
        line = lines[i]
        if (is_header(line)) {
          nm = name_of(line)
          if (nm == "Arch Linux" && !has_standard) { line = prefix_of(line) "dA - Standard"; changed = 1 }
          else if (nm == "Arch Linux (LTS fallback)" && !has_fallback_title) { line = prefix_of(line) "dA - Fallback"; changed = 1 }
        }
        print line
      }
      if (add_recovery && c == insert_after) {
        print ""
        print_recovery(fallback)
        if (tnext[c] <= n) print ""
        changed = 1
      }
    }
    exit changed ? 0 : 3
  }
  function print_recovery(e,   i, cmdline, indent, opts, k, words, j, has, out, stop) {
    stop = own_end(e)
    cmdline = ""
    for (i = hstart[e] + 1; i <= stop; i++)
      if (cmdline == "" && lines[i] ~ /^[[:space:]]*cmdline:/) cmdline = lines[i]
    indent = cmdline
    sub(/cmdline:.*/, "", indent)
    if (indent == "" && cmdline ~ /^cmdline:/) indent = "    "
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
    print indent "path: boot():" shared "/vmlinuz-linux-lts"
    print out
    for (i = hstart[e] + 1; i <= stop; i++) {
      if (lines[i] ~ /^[[:space:]]*module_path:/ && lines[i] !~ /initramfs-[^[:space:]\/]*\.img[[:space:]]*$/)
        print lines[i]
    }
    print indent "module_path: boot():" shared "/initramfs-linux-lts.img"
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
