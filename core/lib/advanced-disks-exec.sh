# shellcheck shell=bash
# Advanced disk executor (#562, part 3): install alongside another system into free space,
# with a new dedicated EFI system partition. It only appends the planned partitions to an
# existing GPT and formats only those new partitions and existing partitions whose erasure
# was individually confirmed. Kept partitions are never formatted. It never writes a new GPT, deletes or
# moves partitions, wipes a whole disk, or runs global swapoff, vgchange or mdadm.
#
# Nothing is written before the review, an acknowledgement of other-system warnings, and a
# typed confirmation of every affected disk. Right before writing, the disks are read again
# and compared with a snapshot saved at review time.

AX_TEST_MARKER=demiarch-advanced-loop-or-mock-test
AX_LOG=${DEMIARCH_ADVANCED_LOG:-/tmp/demiarch-advanced-install.log}
AX_DONE=()
AX_MOUNTS=()
AX_SNAPSHOT=''
AX_TMP=''
AX_WROTE=0
AX_ACTIVE=0
declare -A AX_SELECTED=() AX_CONFIRMED=()

ax_log() {
  printf '%s %s\n' "$(date -Iseconds)" "$*" >> "$AX_LOG" 2>/dev/null || true
}

ax_done() {
  AX_DONE+=("$1")
  ax_log "done: $1"
}

# Unmount only the mounts this run made, deepest first.
ax_unmount_own() {
  local i
  for ((i=${#AX_MOUNTS[@]}-1; i>=0; i--)); do
    umount -- "${AX_MOUNTS[i]}" 2>/dev/null || umount -l -- "${AX_MOUNTS[i]}" 2>/dev/null || true
  done
  AX_MOUNTS=()
}

ax_fail() {
  local message=$1 step
  ax_log "failed: $message"
  printf '\nerror: %s\n' "$message" >&2
  if (( AX_WROTE )); then
    ax_unmount_own
    AX_ACTIVE=0
    printf 'The Advanced install stopped. Completed steps:\n' >&2
    if (( ${#AX_DONE[@]} )); then
      for step in "${AX_DONE[@]}"; do printf '  - %s\n' "$step" >&2; done
    else
      printf '  - none\n' >&2
    fi
    printf 'Only the mounts made by this run were unmounted. Nothing is retried automatically.\n' >&2
    printf 'Existing partitions were not deleted or moved. Review the disk before trying again.\n' >&2
    printf 'Details: %s\n' "$AX_LOG" >&2
  else
    printf 'Nothing on your drives was changed.\n' >&2
  fi
  exit 1
}

ax_cleanup() {
  local rc=$?
  if (( rc != 0 && AX_WROTE && AX_ACTIVE )); then
    ax_unmount_own
    ax_log "failed with exit status $rc"
  fi
  [[ -z $AX_TMP ]] || rm -rf -- "$AX_TMP"
  [[ -z ${AUI_PLAN_FILE:-} ]] || rm -f -- "$AUI_PLAN_FILE"
  [[ -z ${AUI_TMP:-} ]] || rm -rf -- "$AUI_TMP"
  return 0
}

# The test hook works only with the exact marker, and only when every target is a loop
# device or the run uses a mock sysroot whose commands are test doubles. A real install
# never sets the marker, and a loop device is never an internal disk otherwise.
ax_test_hook() {
  [[ ${DEMIARCH_ADVANCED_TEST:-} == "$AX_TEST_MARKER" ]]
}

ax_is_loop() {
  [[ $1 =~ ^/dev/loop[0-9]+$ ]]
}

# adv_check_target refuses loop devices. Allow them only for the loop-device test.
ax_check_target_exec() {
  local disk=$1 ss size
  if ax_is_loop "$disk"; then
    ax_test_hook || adv_die "$disk is not an eligible internal disk"
    [[ -z ${AD_DISK["$disk.busy"]:-} ]] || adv_die "$disk is in use: ${AD_DISK["$disk.busy"]}"
    [[ -b $disk ]] || adv_die "$disk is not a block device"
    ss=${AD_DEV["$disk.log-sec"]} size=${AD_DEV["$disk.size"]}
    adv_uint "$size" "size of $disk"
    [[ $ss == 512 || $ss == 4096 ]] || adv_die "$disk has an unsupported logical sector size: $ss"
    AD_DISK["$disk.ss"]=$ss
    AD_DISK["$disk.total"]=$((size / ss))
    AD_DISK["$disk.align"]=$((1048576 / ss))
    return 0
  fi
  adv_check_target "$disk"
}

# Describe every disk for the review-time snapshot.
ax_snapshot() {
  local disk dev
  {
    printf 'mnt %s\n' "${AD_MNT_BUSY:-}"
    for disk in "${AD_DISKS[@]}"; do
      printf 'disk %s serial=%s size=%s gpt=%s blank=%s busy=%s\n' "$disk" \
        "${AD_DEV["$disk.serial"]}" "${AD_DEV["$disk.size"]}" "${AD_DISK["$disk.gpt"]:-}" \
        "${AD_DISK["$disk.blank"]:-}" "${AD_DISK["$disk.busy"]:-}"
      for dev in ${AD_DISK["$disk.parts"]:-}; do
        printf 'part %s start=%s end=%s type=%s partuuid=%s fsuuid=%s busy=%s\n' "$dev" \
          "${AD_PART["$dev.start"]}" "${AD_PART["$dev.end"]}" "${AD_PART["$dev.type"]}" \
          "${AD_DEV["$dev.partuuid"]^^}" "${AD_DEV["$dev.fsuuid"]}" "${AD_DEV["$dev.busy"]:-}"
      done
    done
  } | LC_ALL=C sort
  for disk in "${AD_TARGETS[@]}"; do
    local file
    file=$(adv_file "$disk")
    printf 'gpt %s ' "$disk"
    {
      od -An -v -tx1 -j "${AD_DISK["$disk.ss"]}" -N 512 "$file"
      od -An -v -tx1 -j "$(((AD_DISK["$disk.last"] + 1) * AD_DISK["$disk.ss"]))" \
        -N "$(( AD_DEV["$disk.size"] - (AD_DISK["$disk.last"] + 1) * AD_DISK["$disk.ss"] ))" "$file"
    } | sha256sum
  done
}

# Read every disk again. Targets are fully checked; other disks are recorded as they are.
# Other disks may have unsupported or unreadable layouts; record that without stopping.
ax_read_snapshot_disk() {
  local dev=$1 ss
  if [[ -n ${AD_DISK["$dev.target"]:-} ]]; then
    ax_check_target_exec "$dev"
    adv_read_table "$dev"
  else
    ss=${AD_DEV["$dev.log-sec"]}
    [[ $ss == 512 || $ss == 4096 ]] || ss=512
    AD_DISK["$dev.ss"]=$ss
    if adv_is_uint "${AD_DEV["$dev.size"]}"; then
      AD_DISK["$dev.total"]=$(( AD_DEV["$dev.size"] / ss ))
    else
      AD_DISK["$dev.total"]=0
    fi
    AD_DISK["$dev.align"]=$((1048576 / ss))
    # Read in a subshell so an unreadable unrelated disk does not abort the install.
    if (
      adv_read_table "$dev"
      declare -p AD_DISK AD_PART AD_TGT
    ) > "$AX_TMP/other-disk" 2>/dev/null; then
      # shellcheck source=/dev/null
      source "$AX_TMP/other-disk"
    else
      AD_DISK["$dev.gpt"]=unreadable
      AD_DISK["$dev.parts"]=''
    fi
  fi
}

ax_probe_all() {
  local i dev m ss
  AD_DISKS=() AD_DEVICES=() AD_TARGETS=() AD_MNT_BUSY=''
  # These arrays are shared with the planner, which refills and reads them.
  # shellcheck disable=SC2034
  AD_DEV=() AD_DISK=() AD_PART=() AD_TGT=() AD_PLAN=() AD_LIVE=()
  adv_run lsblk -J -b -o NAME,PATH,KNAME,TYPE,SIZE,LOG-SEC,MAJ:MIN,MODEL,SERIAL,TRAN,RO,RM,PTTYPE,PTUUID,PARTTYPE,PARTUUID,PARTN,PARTLABEL,START,FSTYPE,UUID,LABEL,MOUNTPOINTS
  (( AD_RC == 0 )) || adv_die "cannot list block devices: $AD_OUT"
  adv_load_json "$AD_OUT" "lsblk output"
  [[ ${AD_JT[.blockdevices]:-} == array ]] || adv_die "lsblk returned no block device list"
  i=0
  while [[ -n ${AD_JT[".blockdevices[$i]"]:-} ]]; do
    adv_walk_lsblk ".blockdevices[$i]" '' ''
    i=$((i + 1))
  done
  adv_scan_usage
  adv_scan_signatures
  # AD_MOUNTS is set by the planner.
  # shellcheck disable=SC2153
  for m in "${AD_MOUNTS[@]}"; do
    [[ -n ${AD_REQ["$m.disk"]:-} ]] || continue
    adv_request_device "$m"
    AD_REQ["$m.disk"]=$AD_RESOLVED
    if [[ -z ${AD_DISK["$AD_RESOLVED.target"]:-} ]]; then
      AD_DISK["$AD_RESOLVED.target"]=1
      AD_TARGETS+=("$AD_RESOLVED")
    fi
  done
  for dev in "${AD_DISKS[@]}"; do
    ax_read_snapshot_disk "$dev"
  done
}

ax_other_system_warnings() {
  local text
  text=$(adv_warnings)
  [[ $text != $'Warnings:\n  none' ]]
}

ax_read_line() {
  local prompt=$1
  AX_ANSWER=''
  if ax_test_hook && [[ ! -t 0 ]]; then
    IFS= read -r AX_ANSWER || AX_ANSWER=''
  else
    IFS= read -r -p "$prompt" AX_ANSWER < /dev/tty || AX_ANSWER=''
  fi
}

ax_refuse_bypass() {
  if [[ -n ${AD_YES_SEEN:-} || ${DEMIARCH_YES:-} == yes || ${WIZ_CONFIRMED:-0} == 1 ]]; then
    adv_die "Advanced mode never skips its typed confirmation (--yes, DEMIARCH_YES and WIZ_CONFIRMED do not apply)"
  fi
}

# Remember the selected existing partitions exactly as the planner showed them.
ax_save_selected() {
  local m
  AX_SELECTED=()
  for m in "${AD_MOUNTS[@]}"; do
    [[ -n ${AD_PLAN["$m.action"]:-} ]] || continue
    AX_SELECTED["$m.part"]=${AD_PLAN["$m.part"]}
    AX_SELECTED["$m.disk"]=${AD_PLAN["$m.disk"]}
    AX_SELECTED["$m.number"]=${AD_PLAN["$m.number"]}
    AX_SELECTED["$m.identity"]="${AD_PLAN["$m.disk"]} ${AD_PLAN["$m.part"]} ${AD_PLAN["$m.number"]} ${AD_PLAN["$m.start"]} $((AD_PLAN["$m.end"] - AD_PLAN["$m.start"])) ${AD_PLAN["$m.type"]} ${AD_PLAN["$m.partuuid"]}"$'\n'"${AD_PLAN["$m.signature"]}"
  done
}

# Read the partition table and filesystem signature again, directly from the devices.
ax_check_selected() {
  local m=$1 part disk number line now ss
  local -a entry=()
  part=${AX_SELECTED["$m.part"]:-}
  [[ -n $part ]] || adv_die "no reviewed identity for the selected partition $m"
  disk=${AX_SELECTED["$m.disk"]}
  number=${AX_SELECTED["$m.number"]}
  # A fresh probe clears the plan; the comparison applies once the plan is rebuilt.
  if [[ -n ${AD_PLAN["$m.part"]:-} ]]; then
    [[ ${AD_PLAN["$m.part"]} == "$part" && ${AD_PLAN["$m.disk"]:-} == "$disk" ]] \
      || adv_die "selected partition $part no longer matches the review"
  fi
  ax_table_entries "$disk" || adv_die "cannot read the partition table of $disk"
  line=$(awk -v n="$number" '$1 == n' <<< "$AX_ENTRIES")
  adv_signature "$part"
  now="$disk $part $line"$'\n'"$AD_SIG"
  if [[ $now != "${AX_SELECTED["$m.identity"]}" ]]; then
    printf 'error: selected partition %s changed since the review:\n' "$part" >&2
    diff -u --label reviewed --label now \
      <(printf '%s\n' "${AX_SELECTED["$m.identity"]}") \
      <(printf '%s\n' "$now") >&2 || true
    adv_die "review the disks again before installing"
  fi
  adv_resolve "${AD_REQ["$m.original"]}"
  [[ $AD_RESOLVED == "$part" && ${AD_DEV["$part.owner"]:-} == "$disk" \
     && ${AD_DEV["$part.parent"]:-} == "$disk" \
     && ${AD_DEV["$part.partuuid"]^^} == "${line##* }" ]] \
    || adv_die "selected partition $part changed since the review; the kernel reports a different partition"
  ss=${AD_DISK["$disk.ss"]}
  read -r -a entry <<< "$line"
  if ! adv_is_uint "${AD_DEV["$part.start"]:-}" || ! adv_is_uint "${AD_DEV["$part.size"]:-}"; then
    adv_die "selected partition $part changed since the review; the kernel reports a different layout"
  fi
  if (( AD_DEV["$part.start"] * 512 != entry[1] * ss || AD_DEV["$part.size"] != entry[2] * ss )) \
     || [[ ${AD_DEV["$part.parttype"]^^} != "${entry[3]}" ]]; then
    adv_die "selected partition $part changed since the review; the kernel reports a different layout"
  fi
  local previous_mnt=${AD_MNT_BUSY:-}
  adv_scan_usage
  AD_MNT_BUSY=$previous_mnt
  [[ -z ${AD_DEV["$part.busy"]:-} ]] \
    || adv_die "selected partition $part ${AD_DEV["$part.busy"]}; review the disks again before installing"
}

ax_check_all_selected() {
  local m
  for m in "${AD_MOUNTS[@]}"; do
    [[ -n ${AX_SELECTED["$m.part"]:-} ]] || continue
    ax_check_selected "$m"
  done
  return 0
}

ax_confirm() {
  local disk m part erasing=0 other_prompt
  other_prompt="Other systems were found and stay untouched. Type  understood  to continue: "
  AX_CONFIRMED=()
  for m in "${AD_MOUNTS[@]}"; do
    if [[ ${AD_PLAN["$m.action"]:-} == format ]]; then
      erasing=1
      other_prompt="Other systems were found. Only the partitions shown above will be formatted. Type  understood  to continue: "
    fi
  done
  ax_refuse_bypass
  if ! ax_test_hook; then
    { : < /dev/tty; } 2>/dev/null || adv_die "Advanced mode needs a terminal for its typed confirmation"
  fi
  if ax_other_system_warnings; then
    ax_read_line "$other_prompt"
    [[ $AX_ANSWER == understood ]] || adv_die "the warnings were not acknowledged, so nothing was done"
  fi
  for disk in "${AD_TARGETS[@]}"; do
    ax_read_line "Type  $disk  to add demiArch to this disk: "
    [[ $AX_ANSWER == "$disk" ]] || adv_die "you typed '$AX_ANSWER', not $disk, so nothing was done"
  done
  (( erasing )) || return 0
  ax_refuse_bypass
  for m in "${AD_MOUNTS[@]}"; do
    [[ ${AD_PLAN["$m.action"]:-} == format ]] || continue
    part=${AD_PLAN["$m.part"]}
    printf '\n%s\n' "$(adv_erase_summary "$part")"
    printf 'It will become %s (%s).\n' "$m" "${AD_PLAN["$m.fs"]}"
    ax_read_line "Type  $part  to erase this existing partition: "
    [[ $AX_ANSWER == "$part" ]] || adv_die "you typed '$AX_ANSWER', not $part, so nothing was done"
    AX_CONFIRMED["$part"]=1
    printf 'Erasing %s was confirmed.\n' "$part"
  done
}


ax_require_same_snapshot() {
  local now=$AX_TMP/now
  ax_probe_all
  ax_check_all_selected
  ax_snapshot > "$now"
  if ! cmp -s "$AX_SNAPSHOT" "$now"; then
    printf 'error: the disks changed since the review:\n' >&2
    diff -u "$AX_SNAPSHOT" "$now" >&2 || true
    adv_die "review the disks again before installing"
  fi
  [[ -z $AD_MNT_BUSY ]] || adv_die "$AD_MNT_BUSY is already mounted; unmount it before installing"
}

# Planned partitions, as "mount disk number part start end".
ax_planned() {
  local disk m
  for disk in "${AD_TARGETS[@]}"; do
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      printf '%s %s %s %s %s %s\n' "$m" "$disk" "${AD_PLAN["$m.number"]}" "${AD_PLAN["$m.part"]}" \
        "${AD_PLAN["$m.start"]}" "${AD_PLAN["$m.end"]}"
    done
  done
}

ax_append_partitions() {
  local disk m script size
  for disk in "${AD_TARGETS[@]}"; do
    [[ ${AD_DISK["$disk.blank"]:-0} != 1 ]] || ax_fail "$disk has no partition table; Advanced mode does not write a new GPT"
    script=''
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
      size=$((AD_PLAN["$m.end"] - AD_PLAN["$m.start"]))
      script+="${AD_PLAN["$m.number"]} : start=${AD_PLAN["$m.start"]}, size=$size, type=${AD_PLAN["$m.type"]}, name=\"${AD_PLAN["$m.name"]}\""$'\n'
    done
    [[ -n $script ]] || continue
    AX_WROTE=1
    printf '%s' "$script" | sfdisk --append --wipe never --wipe-partitions never "$disk" >> "$AX_LOG" 2>&1 \
      || ax_fail "could not add the planned partitions to $disk"
    ax_done "added planned partitions to $disk"
  done
  udevadm settle >> "$AX_LOG" 2>&1 || true
  ax_settle_nodes
}

# Wait briefly for the new partition device nodes.
ax_settle_nodes() {
  local tries=0 m part missing
  while (( tries < 50 )); do
    missing=0
    for m in "${AD_MOUNTS[@]}"; do
      part=${AD_PLAN["$m.part"]:-}
      [[ -n $part ]] || continue
      if ax_test_hook && [[ -n $AD_ROOT ]]; then
        [[ -e $AD_ROOT$part ]] || missing=1
      else
        [[ -b $part ]] || missing=1
      fi
    done
    (( missing )) || return 0
    sleep 0.1
    tries=$((tries + 1))
  done
  ax_fail "the new partition devices did not appear"
}

# Read a disk's GPT entries as "number start size type partuuid" lines (read-only sfdisk --json).
ax_table_entries() {
  local disk=$1
  AX_ENTRIES=''
  adv_run sfdisk --json "$disk"
  (( AD_RC == 0 )) || return 1
  adv_load_json "$AD_OUT" "the partition table of $disk"
  local i=0 b node num
  AX_ENTRIES=''
  while [[ -n ${AD_JT[".partitiontable.partitions[$i]"]:-} ]]; do
    b=".partitiontable.partitions[$i]"
    node=${AD_J["$b.node"]:-}
    num=${node##*[!0-9]}
    AX_ENTRIES+="$num ${AD_J["$b.start"]:-} ${AD_J["$b.size"]:-} ${AD_J["$b.type"]^^} ${AD_J["$b.uuid"]^^}"$'\n'
    i=$((i + 1))
  done
}

# Each new partition must sit exactly where planned, and every old partition must be unchanged.
ax_verify_new_partitions() {
  local m disk part start end number line
  for disk in "${AD_TARGETS[@]}"; do
    ax_table_entries "$disk" || ax_fail "cannot read the partition table of $disk"
    printf '%s\n' "$AX_ENTRIES" > "$AX_TMP/entries.${disk##*/}"
  done
  for m in "${AD_MOUNTS[@]}"; do
    part=${AD_PLAN["$m.part"]:-}
    [[ -n $part ]] || continue
    disk=${AD_PLAN["$m.disk"]} number=${AD_PLAN["$m.number"]}
    start=${AD_PLAN["$m.start"]} end=${AD_PLAN["$m.end"]}
    [[ -b $part || -n $AD_ROOT ]] || ax_fail "$part was not created"
    line=$(awk -v n="$number" '$1 == n' "$AX_TMP/entries.${disk##*/}")
    [[ -n $line ]] || ax_fail "$part is missing from the partition table"
    [[ $line == "$number $start $((end - start)) ${AD_PLAN["$m.type"]} "* ]] \
      || ax_fail "$part is not at its planned sectors $start-$((end - 1))"
    if [[ -n ${AD_PLAN["$m.action"]:-} ]]; then
      [[ $line == "$number $start $((end - start)) ${AD_PLAN["$m.type"]} ${AD_PLAN["$m.partuuid"]}" ]] \
        || ax_fail "existing partition $part changed"
    fi
  done
  ax_verify_old_partitions
}

# Every partition recorded at review time keeps its number, start, size, type and PARTUUID,
# and no partition other than the planned ones was added.
ax_verify_old_partitions() {
  local kind dev rest start end num disk line planned
  while read -r kind dev rest; do
    [[ $kind == part ]] || continue
    start=${rest#start=}; start=${start%% *}
    end=${rest#*end=}; end=${end%% *}
    disk=${AD_DEV["$dev.owner"]}
    num=${AD_DEV["$dev.partn"]}
    if [[ -z ${AD_TARGETS[*]} ]] || [[ " ${AD_TARGETS[*]} " != *" $disk "* ]]; then
      continue
    fi
    line=$(awk -v n="$num" '$1 == n' "$AX_TMP/entries.${disk##*/}")
    [[ $line == "$num $start $((end - start)) ${AD_PART["$dev.type"]} ${AD_DEV["$dev.partuuid"]^^}" ]] \
      || ax_fail "existing partition $dev changed"
  done < "$AX_SNAPSHOT"
  for disk in "${AD_TARGETS[@]}"; do
    while read -r num start end rest; do
      [[ -n $num ]] || continue
      planned=0
      for m in "${AD_MOUNTS[@]}"; do
        [[ -z ${AD_PLAN["$m.action"]:-} && ${AD_PLAN["$m.disk"]:-} == "$disk" && ${AD_PLAN["$m.number"]:-} == "$num" ]] && planned=1
      done
      (( planned )) && continue
      grep -q "^part $(adv_partname "$disk" "$num") " "$AX_SNAPSHOT" \
        || ax_fail "unexpected partition $num on $disk"
    done < "$AX_TMP/entries.${disk##*/}"
  done
}

ax_format() {
  local m part action
  ax_check_all_selected
  for m in "${AD_MOUNTS[@]}"; do
    part=${AD_PLAN["$m.part"]:-}
    [[ -n $part ]] || continue
    action=${AD_PLAN["$m.action"]:-}
    case $action in
      keep)
        ax_check_selected "$m"
        ax_done "kept existing partition $part for $m without formatting"
        continue ;;
      format)
        [[ ${AX_CONFIRMED["$part"]:-} == 1 ]] \
          || ax_fail "erasing $part was not confirmed"
        ax_check_selected "$m" ;;
      '')
        if grep -qF "part $part start=" "$AX_SNAPSHOT"; then
          ax_fail "$part is an existing partition that was not selected for formatting"
        fi ;;
      *) ax_fail "unknown action for $part" ;;
    esac
    AX_WROTE=1
    wipefs --all --force "$part" >> "$AX_LOG" 2>&1 || ax_fail "could not clear signatures on the partition $part"
    case $m in
      /boot) mkfs.fat -F 32 -n DEMIARCH "$part" >> "$AX_LOG" 2>&1 || ax_fail "could not format $part as FAT32" ;;
      /) mkfs.btrfs -f -L demiarch "$part" >> "$AX_LOG" 2>&1 || ax_fail "could not format $part as Btrfs" ;;
      /home) mkfs.btrfs -f -L demiarch-home "$part" >> "$AX_LOG" 2>&1 || ax_fail "could not format $part as Btrfs" ;;
      swap) mkswap -L demiarch-swap "$part" >> "$AX_LOG" 2>&1 || ax_fail "could not format $part as swap" ;;
    esac
    if [[ $action == format ]]; then
      ax_done "formatted existing partition $part for $m"
    else
      ax_done "formatted new partition $part"
    fi
  done
  udevadm settle >> "$AX_LOG" 2>&1 || true
}

ax_mount() {
  local root=${AD_PLAN["/.part"]} boot=${AD_PLAN["/boot.part"]} sub opts=noatime,compress=zstd
  mount "$root" /mnt || ax_fail "could not mount $root"
  AX_MOUNTS+=(/mnt)
  for sub in @ @home @log @pkg @snapshots; do
    if [[ $sub == @home && -n ${AD_PLAN["/home.part"]:-} ]]; then continue; fi
    btrfs subvolume create "/mnt/$sub" >> "$AX_LOG" 2>&1 || ax_fail "could not create subvolume $sub"
  done
  umount /mnt || ax_fail "could not unmount $root"
  AX_MOUNTS=()
  mount -o "$opts,subvol=@" "$root" /mnt || ax_fail "could not mount $root"
  AX_MOUNTS+=(/mnt)
  if [[ ${AD_PLAN["/home.action"]:-} == keep ]]; then
    ax_check_selected /home
    mount --mkdir -t "${AD_PLAN["/home.fs"]}" -o noatime "${AD_PLAN["/home.part"]}" /mnt/home \
      || ax_fail "could not mount ${AD_PLAN["/home.part"]} at /mnt/home"
  elif [[ -n ${AD_PLAN["/home.part"]:-} ]]; then
    mount --mkdir -t btrfs -o defaults "${AD_PLAN["/home.part"]}" /mnt/home \
      || ax_fail "could not mount ${AD_PLAN["/home.part"]} at /mnt/home"
  else
    mount --mkdir -o "$opts,subvol=@home" "$root" /mnt/home || ax_fail "could not mount /mnt/home"
  fi
  AX_MOUNTS+=(/mnt/home)
  mount --mkdir -o "$opts,subvol=@log" "$root" /mnt/var/log || ax_fail "could not mount /mnt/var/log"
  AX_MOUNTS+=(/mnt/var/log)
  mount --mkdir -o "$opts,subvol=@pkg" "$root" /mnt/var/cache/pacman/pkg || ax_fail "could not mount the package cache"
  AX_MOUNTS+=(/mnt/var/cache/pacman/pkg)
  mount --mkdir -o "$opts,subvol=@snapshots" "$root" /mnt/.snapshots || ax_fail "could not mount /mnt/.snapshots"
  AX_MOUNTS+=(/mnt/.snapshots)
  mount --mkdir "$boot" /mnt/boot || ax_fail "could not mount $boot at /mnt/boot"
  AX_MOUNTS+=(/mnt/boot)
  ax_done "mounted the new partitions at /mnt"
}

# Account and system answers, asked before the typed confirmation. Preset variables are kept.
ax_questions() {
  local reply
  [[ -n ${DEMIARCH_HOSTNAME:-} ]] || DEMIARCH_HOSTNAME=demiarch
  if [[ -z ${DEMIARCH_USER:-} ]]; then
    ax_read_line "Your username (lowercase, like alex): "
    DEMIARCH_USER=$AX_ANSWER
  fi
  [[ $DEMIARCH_USER =~ ^[a-z_][a-z0-9_-]*$ ]] || adv_die "invalid username: $DEMIARCH_USER"
  if [[ -z ${DEMIARCH_PASSWORD:-} ]]; then
    if ax_test_hook && [[ ! -t 0 ]]; then
      IFS= read -r DEMIARCH_PASSWORD || true
    else
      IFS= read -r -s -p "Password for $DEMIARCH_USER: " DEMIARCH_PASSWORD < /dev/tty || true
      echo
    fi
  fi
  [[ -n ${DEMIARCH_PASSWORD:-} ]] || adv_die "the password can't be empty"
  DEMIARCH_TIMEZONE=${DEMIARCH_TIMEZONE:-UTC}
  DEMIARCH_LOCALE=${DEMIARCH_LOCALE:-en_US.UTF-8}
  DEMIARCH_KEYMAP=${DEMIARCH_KEYMAP:-us}
  if [[ -z ${DEMIARCH_PROFILE:-} ]]; then
    ax_read_line "Desktop: 1 Hyprland, 2 Minimal [1]: "
    reply=${AX_ANSWER:-1}
    case $reply in
      1) DEMIARCH_PROFILE=floating ;;
      2) DEMIARCH_PROFILE=none ;;
      *) adv_die "choose 1 or 2" ;;
    esac
  fi
  case $DEMIARCH_PROFILE in
    hyprland|floating) DEMIARCH_PROFILE=floating ;;
    tiling|native) DEMIARCH_PROFILE=tiling ;;
    minimal|none) DEMIARCH_PROFILE=none ;;
    *) adv_die "DEMIARCH_PROFILE must be hyprland, minimal, floating, tiling or none" ;;
  esac
}

ax_prepare_system_install() {
  local repo=$1
  local -a gpu_packages=()
  # The planner runs under set -f; restore pathname expansion for hardware detection
  # and the shared system installation (mkinitcpio_prepare_kernels, presets, etc.).
  set +f
  REPOSITORY_DIRECTORY=$repo
  DEMIARCH_ROOT=$repo/core
  # shellcheck source=core/lib/hardware.sh
  source "$repo/core/lib/hardware.sh"
  # shellcheck source=core/lib/packages.sh
  source "$repo/core/lib/packages.sh"
  # shellcheck source=core/lib/state.sh
  source "$repo/core/lib/state.sh"
  # shellcheck source=core/lib/integrity.sh
  source "$repo/core/lib/integrity.sh"
  if ! declare -F wiz_valid_timezone >/dev/null; then
    # shellcheck source=core/lib/wizard.sh
    source "$repo/core/lib/wizard.sh"
  fi
  hardware_detect
  HW_KERNELS="linux linux-lts"
  hardware_choose_gpu_packages "$HW_KERNELS"
  PACKAGES=(
    base linux linux-lts linux-lts-headers
    limine efibootmgr
    networkmanager
    btrfs-progs snapper snap-pac
    sudo base-devel git
    nano man-db man-pages texinfo
    zram-generator
  )
  [[ -z $HW_FIRMWARE ]] || PACKAGES+=("$HW_FIRMWARE")
  [[ -z $HW_MICROCODE ]] || PACKAGES+=("$HW_MICROCODE")
  read -r -a gpu_packages <<< "$HW_GPU_PACKAGES"
  PACKAGES+=("${gpu_packages[@]}")
  if [[ $HW_LIB32_DRIVERS == yes ]]; then
    read -r -a gpu_packages <<< "$HW_GPU_PACKAGES_32BIT"
    PACKAGES+=("${gpu_packages[@]}")
  fi
  HW_ROOT_FILESYSTEM=btrfs HW_BOOTLOADER=limine
  HW_STORAGE_DISKS=${AD_PLAN["/.disk"]} HW_STORAGE_LAYOUT=single
  if [[ ! -v DEMIARCH_SKIP_APPS ]]; then
    DEMIARCH_SKIP_APPS=$DEMIARCH_DEFAULT_OFF_APPS
  fi
  DEMIARCH_SKIP_APPS=$(desktop_skipped_apps)
  [[ $DEMIARCH_PROFILE == none ]] && DEMIARCH_SKIP_APPS=
  if [[ $DEMIARCH_PROFILE == none ]]; then
    DEMIARCH_LOCAL_ASSISTANT=no
  elif [[ ! -v DEMIARCH_LOCAL_ASSISTANT ]]; then
    DEMIARCH_LOCAL_ASSISTANT=$(hardware_assistant_default_on)
  fi
  INSTALL_CHANNEL=''
  if [[ -n ${DEMIARCH_CHANNEL:-} ]]; then
    INSTALL_CHANNEL=$(channel_name "$DEMIARCH_CHANNEL")
  fi
  ROOT=${AD_PLAN["/.part"]}
  # Installation state shared with the installer.
  # shellcheck disable=SC2034
  ESP=${AD_PLAN["/boot.part"]}
  BOOT_DISK=${AD_PLAN["/boot.disk"]}
  ESP_PART=${AD_PLAN["/boot.number"]}
  # Installation state shared with the installer.
  # shellcheck disable=SC2034
  SUBVOLUMES=(@ @home @log @pkg @snapshots)
  if [[ -n ${AD_PLAN["/home.part"]:-} ]]; then
    # shellcheck disable=SC2034
    SUBVOLUMES=(@ @log @pkg @snapshots)
  fi
  ADVANCED_INSTALL=1
  ax_prepare_fstab
  # Installation state shared with the installer.
  # shellcheck disable=SC2034
  CHANGED=1
  WIZ_ACTIVE=0
  # shellcheck source=core/lib/install-system.sh
  source "$repo/core/lib/install-system.sh"
}

# Prepare UUID-based fstab entries for separate /home and swap partitions.
ax_prepare_fstab() {
  local m part uuid fs
  ADVANCED_HOME_FSTAB='' ADVANCED_SWAP_FSTAB='' ADVANCED_KEEP_HOME=''
  ADVANCED_SWAP_PART='' ADVANCED_SWAP_PARTUUID=''
  for m in /home swap; do
    part=${AD_PLAN["$m.part"]:-}
    [[ -n $part ]] || continue
    if [[ $m == swap && ${AD_PLAN["$m.action"]:-} == keep ]]; then
      ax_check_selected swap
    fi
    adv_signature "$part"
    uuid=${AD_B[UUID]:-}
    fs=${AD_B[TYPE]:-}
    [[ $uuid =~ ^[A-Za-z0-9-]+$ ]] || ax_fail "cannot read the filesystem UUID of $part"
    if [[ ${AD_PLAN["$m.action"]:-} == keep ]]; then
      [[ $uuid == "${AD_PLAN["$m.fsuuid"]}" ]] || ax_fail "the filesystem UUID of $part changed"
    fi
    if [[ $m == /home ]]; then
      case $fs in
        xfs) ADVANCED_HOME_FSTAB="UUID=$uuid /home xfs defaults,noatime 0 0" ;;
        ext4|btrfs) ADVANCED_HOME_FSTAB="UUID=$uuid /home $fs defaults,noatime 0 0" ;;
        *) ax_fail "cannot add $part to fstab: unexpected filesystem $fs" ;;
      esac
    else
      [[ $fs == swap ]] || ax_fail "cannot add $part to fstab: it is not swap"
      ADVANCED_SWAP_FSTAB="UUID=$uuid none swap defaults 0 0"
      ADVANCED_SWAP_PART=$part
      ADVANCED_SWAP_PARTUUID=${AD_PLAN["$m.partuuid"]:-${AD_DEV["$part.partuuid"]:-}}
    fi
  done
  if [[ ${AD_PLAN["/home.action"]:-} == keep ]]; then ADVANCED_KEEP_HOME=1; fi
  DEMIARCH_KEPT_HOME=$ADVANCED_KEEP_HOME
  case "${AD_PLAN["/home.fs"]:-}" in
    xfs) PACKAGES+=(xfsprogs) ;;
  esac
  if (( ${#AD_TARGETS[@]} > 1 )); then
    HW_STORAGE_DISKS="${AD_TARGETS[*]}"
  fi
  return 0
}

# Replace generated entries for separate /home and swap with entries by filesystem UUID.
ax_write_system_fstab() {
  local file=$1 tmp
  tmp=$(mktemp) || die "cannot create a temporary fstab file"
  if ! axf_part="${ADVANCED_SWAP_PART:-}" axf_partuuid="${ADVANCED_SWAP_PARTUUID:-}" awk -v home="${ADVANCED_HOME_FSTAB:-}" -v swap="${ADVANCED_SWAP_FSTAB:-}" '
      home != "" && $1 !~ /^#/ && $2 == "/home" { next }
      swap != "" && $1 !~ /^#/ && $3 == "swap" {
        split(swap, wanted, " ")
        src = $1
        gsub(/"/, "", src)
        if (src == wanted[1]) next
        if (ENVIRON["axf_part"] != "" && src == ENVIRON["axf_part"]) next
        if (src == "/dev/disk/by-uuid/" substr(wanted[1], 6)) next
        partuuid = tolower(ENVIRON["axf_partuuid"])
        if (partuuid != "") {
          if (tolower(src) == "partuuid=" partuuid) next
          if (tolower(src) == "/dev/disk/by-partuuid/" partuuid) next
        }
      }
      { print }
      END {
        if (home != "") print home
        if (swap != "") print swap
      }' "$file" > "$tmp"; then
    rm -f -- "$tmp"
    die "cannot write $file"
  fi
  cat "$tmp" > "$file" || { rm -f -- "$tmp"; die "cannot write $file"; }
  rm -f -- "$tmp"
}

# Refresh the kernel's partition list and GPT records after appending.
ax_probe_partitions_only() {
  local dev i
  # Shared with the planner.
  # shellcheck disable=SC2034
  AD_DISKS=() AD_DEVICES=() AD_DEV=()
  adv_run lsblk -J -b -o NAME,PATH,KNAME,TYPE,SIZE,LOG-SEC,MAJ:MIN,MODEL,SERIAL,TRAN,RO,RM,PTTYPE,PTUUID,PARTTYPE,PARTUUID,PARTN,PARTLABEL,START,FSTYPE,UUID,LABEL,MOUNTPOINTS
  (( AD_RC == 0 )) || ax_fail "cannot list block devices after adding partitions: $AD_OUT"
  adv_load_json "$AD_OUT" "lsblk output"
  i=0
  while [[ -n ${AD_JT[".blockdevices[$i]"]:-} ]]; do
    adv_walk_lsblk ".blockdevices[$i]" '' ''
    i=$((i + 1))
  done
  adv_scan_signatures
  for dev in "${AD_TARGETS[@]}"; do
    AD_DISK["$dev.parts"]=''
    adv_read_table "$dev"
  done
}

# Entry after the plan is allocated and the review printed. Runs inside the planner subshell.
adv_execute() {
  local repo=$1 m
  AX_TMP=$(mktemp -d) || adv_die "cannot create a temporary directory"
  trap ax_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP
  AX_ACTIVE=1

  for m in "${AD_TARGETS[@]}"; do
    [[ ${AD_DISK["$m.blank"]:-0} != 1 ]] \
      || adv_die "$m has no partition table; Advanced mode only adds partitions to an existing GPT"
  done
  ax_refuse_bypass
  [[ -z $AD_MNT_BUSY ]] || adv_die "$AD_MNT_BUSY is already mounted; unmount it before installing"
  if ! ax_test_hook; then
    [[ -d /run/archiso ]] || adv_die "this only runs from the Arch ISO. This is an installed system, so nothing was touched."
    [[ $EUID -eq 0 ]] || adv_die "this has to run as root"
    [[ -z ${DEMIARCH_SYSROOT:-} ]] || adv_die "DEMIARCH_SYSROOT is only for dry runs and tests"
  elif [[ -n ${DEMIARCH_SYSROOT:-} ]]; then
    # A mock sysroot may only run with test doubles, never with the system disk tools.
    local tool resolved
    local -a mock_tools=(lsblk blkid sfdisk wipefs mkfs.fat mkfs.btrfs mount umount btrfs udevadm)
    if [[ -n ${AD_PLAN["swap.part"]:-} && ${AD_PLAN["swap.action"]:-} != keep ]]; then
      mock_tools+=(mkswap)
    fi
    for tool in "${mock_tools[@]}"; do
      resolved=$(command -v "$tool" || true)
      if [[ -n $resolved ]]; then
        case $resolved in
          /usr/bin/*|/bin/*|/usr/sbin/*|/sbin/*|/usr/local/bin/*|/usr/local/sbin/*)
            adv_die "the Advanced mock test hook requires a test double for $tool" ;;
        esac
        resolved=$(readlink -f -- "$resolved" || true)
      fi
      case $resolved in
        ''|/usr/bin/*|/bin/*|/usr/sbin/*|/sbin/*|/usr/local/bin/*|/usr/local/sbin/*)
          adv_die "the Advanced mock test hook requires a test double for $tool" ;;
      esac
    done
  else
    for m in "${AD_TARGETS[@]}"; do
      ax_is_loop "$m" || adv_die "the Advanced test hook only works on loop devices"
    done
  fi

  # Capture the other disks as well, using the same checks as the final re-read.
  for m in "${AD_DISKS[@]}"; do
    if [[ -z ${AD_DISK["$m.target"]:-} ]]; then
      ax_read_snapshot_disk "$m"
    fi
  done
  ax_snapshot > "$AX_TMP/review"
  AX_SNAPSHOT=$AX_TMP/review
  ax_save_selected
  printf '\nNothing has been written yet.\n'
  ax_questions
  ax_confirm

  # Read the disks again right before writing, and plan again on the fresh data.
  local saved_plan=$AX_TMP/planned
  ax_planned > "$saved_plan"
  ax_require_same_snapshot
  for m in "${AD_TARGETS[@]}"; do
    adv_allocate "$m"
  done
  ax_planned > "$AX_TMP/replanned"
  cmp -s "$saved_plan" "$AX_TMP/replanned" || adv_die "the planned layout no longer matches the disks; review them again"
  ax_check_all_selected

  : > "$AX_LOG" 2>/dev/null || true
  ax_log "Advanced install confirmed for ${AD_TARGETS[*]}"
  ax_append_partitions
  ax_probe_partitions_only
  ax_verify_new_partitions
  ax_format
  ax_mount

  if ax_test_hook && [[ ${DEMIARCH_ADVANCED_STOP_AFTER:-} == mount ]]; then
    ax_log "stopped after mounting (test hook)"
    echo "Stopped after mounting (test hook)."
    return 0
  fi

  ax_prepare_system_install "$repo"
  install_system_after_mount
  AX_ACTIVE=0
}
