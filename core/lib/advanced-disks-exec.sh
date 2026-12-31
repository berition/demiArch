# shellcheck shell=bash
# Advanced disk executor (#562, part 3): install alongside another system into free space,
# with a new dedicated EFI system partition. It only appends the planned partitions to an
# existing GPT, or creates a GPT on a completely blank disk first, and formats only those new
# partitions and existing partitions whose erasure was individually confirmed. Kept partitions
# are never formatted. It never replaces a partition table, deletes or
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
declare -A AX_SELECTED=() AX_CONFIRMED=()
# Blank target disks this run has not started writing. Cleanup must never claim their partitions.
declare -A AX_BLANK_PENDING=()
AX_CLEANED=0
AX_SKIP_CLEANUP=0
AX_REUSE=0
AX_STATE_NAME=.demiarch-advanced-created
# Partitions this run created, one "partuuid disk role start size type" line each.
AX_CREATED=()
# Partitions left by an earlier Advanced run that this run reuses.
AX_LEFT=()
AX_LEFT_STATE=''
AX_LEFT_OLD=''
# Set when the leftovers were found from their GPT partition names alone.
AX_LEFT_TAGS=0
# Short random id for this run, written into the GPT name of each partition it creates.
AX_RUN_ID=''
AX_MARKED=0
AX_ESP_FORGOTTEN=0
AX_OS=0
AX_BOOT=0
AX_LEFT_REJECTED=0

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
      printf 'The Advanced install stopped. Completed steps:\n' >&2
    if (( ${#AX_DONE[@]} )); then
      for step in "${AX_DONE[@]}"; do printf '  - %s\n' "$step" >&2; done
    else
      printf '  - none\n' >&2
    fi
    printf 'Nothing is retried automatically.\n' >&2
    printf 'Existing partitions were not deleted or moved. Review the disk before trying again.\n' >&2
    printf 'Details: %s\n' "$AX_LOG" >&2
  else
    printf 'Nothing on your drives was changed.\n' >&2
  fi
  exit 1
}

ax_cleanup() {
  local rc=$?
  if (( rc != 0 )) && (( AX_WROTE || AX_REUSE )); then
    ax_unmount_own
    if (( ! AX_SKIP_CLEANUP && ! AX_CLEANED )); then
      AX_CLEANED=1
      ax_log "failed with exit status $rc"
      if (( AX_REUSE )); then
        printf 'The reused partitions from the earlier Advanced run were kept; the next run offers them again.\n' >&2
      else
        ax_remove_created || true
      fi
    fi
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

# 1, true, yes, y and on, in any letter case, count as set. Empty and 0 do not.
ax_truthy() {
  case ${1,,} in
    1|true|yes|y|on) return 0 ;;
  esac
  return 1
}

ax_refuse_bypass() {
  if [[ -n ${AD_YES_SEEN:-} ]] || ax_truthy "${DEMIARCH_YES:-}" || ax_truthy "${WIZ_CONFIRMED:-}"; then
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
    if [[ ${AD_DISK["$disk.blank"]:-0} == 1 ]]; then
      printf 'A new GPT partition table will be created on %s.\n' "$disk"
    fi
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

# Create a GPT only on a disk that is still completely blank right before writing.
ax_init_blank() {
  local disk=$1 size ss serial
  size=${AD_DEV["$disk.size"]} ss=${AD_DEV["$disk.log-sec"]} serial=${AD_DEV["$disk.serial"]:-}
  ax_probe_partitions_quiet || ax_fail "cannot list block devices"
  adv_scan_signatures
  adv_scan_usage
  [[ " ${AD_DISKS[*]} " == *" $disk "* ]] || ax_fail "$disk is no longer available"
  [[ ${AD_DEV["$disk.size"]} == "$size" && ${AD_DEV["$disk.log-sec"]} == "$ss" \
     && ${AD_DEV["$disk.serial"]:-} == "$serial" ]] \
    || ax_fail "$disk changed since the review; review the disks again before installing"
  ax_check_target_exec "$disk"
  [[ -z $AD_MNT_BUSY ]] || ax_fail "$AD_MNT_BUSY is already mounted; unmount it before installing"
  adv_run sfdisk --json "$disk"
  if (( AD_RC != 1 )) || [[ $AD_OUT != "sfdisk: $disk: does not contain a recognized partition table" ]]; then
    ax_fail "$disk is no longer a blank disk; review the disks again before installing"
  fi
  adv_check_blank "$disk"

  AX_WROTE=1
  unset "AX_BLANK_PENDING[$disk]"
  printf 'label: gpt\n' | sfdisk --wipe never --wipe-partitions never "$disk" >> "$AX_LOG" 2>&1 \
    || ax_fail "could not create a GPT partition table on $disk"
  ax_done "created a new GPT partition table on $disk"
  udevadm settle >> "$AX_LOG" 2>&1 || true

  ax_table_entries "$disk" || ax_fail "cannot read the new GPT partition table on $disk"
  [[ ${AD_J[.partitiontable.label]:-} == gpt && ${AD_J[.partitiontable.device]:-} == "$disk" \
     && -n ${AD_J[.partitiontable.id]:-} && -z $AX_ENTRIES ]] \
    || ax_fail "$disk does not have the expected new empty GPT partition table"
  # Recovery records identify the disk by the GPT identifier that was just created.
  AD_DISK["$disk.gpt"]=${AD_J[.partitiontable.id]^^}
  AD_DEV["$disk.ptuuid"]=${AD_J[.partitiontable.id]}
}

ax_append_partitions() {
  local disk m script size
  ax_new_run_id
  for disk in "${AD_TARGETS[@]}"; do
    [[ ${AD_DISK["$disk.blank"]:-0} != 1 ]] || AX_BLANK_PENDING["$disk"]=1
  done
  for disk in "${AD_TARGETS[@]}"; do
    script=''
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
      size=$((AD_PLAN["$m.end"] - AD_PLAN["$m.start"]))
      script+="${AD_PLAN["$m.number"]} : start=${AD_PLAN["$m.start"]}, size=$size, type=${AD_PLAN["$m.type"]}, name=\"$(ax_tag_name "$m")\""$'\n'
    done
    [[ -n $script ]] || continue
    if [[ ${AD_DISK["$disk.blank"]:-0} == 1 ]]; then
      ax_init_blank "$disk"
    fi
    AX_WROTE=1
    printf '%s' "$script" | sfdisk --append --wipe never --wipe-partitions never "$disk" >> "$AX_LOG" 2>&1 \
      || { ax_record_created; ax_fail "could not add the planned partitions to $disk"; }
    ax_done "added planned partitions to $disk"
  done
  udevadm settle >> "$AX_LOG" 2>&1 || true
  # Flush the partition tables, which carry the run tags, to the disks before any mkfs,
  # so a power loss during formatting still leaves the tags for the next run to find.
  for disk in "${AD_TARGETS[@]}"; do
    blockdev --flushbufs "$disk" >> "$AX_LOG" 2>&1 || ax_log "could not flush $disk"
  done
  ax_settle_nodes
  ax_record_created
}

# GPT partition names that mark partitions created by an unfinished Advanced run:
#   demiarch-<runid>-<role>   runid: 8 hex digits, one per run; role: esp, root, home or swap
# The GPT keeps them even when the new filesystems were never synced. A successful install
# renames the partitions to their neutral role names ("demiArch ESP", "demiArch root", ...).
ax_new_run_id() {
  local id=''
  [[ -n $AX_RUN_ID ]] && return 0
  id=$(od -An -N4 -tx1 /dev/urandom 2>/dev/null | tr -d ' \n')
  [[ $id =~ ^[0-9a-f]{8}$ ]] || id=$(printf '%08x' "$(( (RANDOM << 15 | RANDOM) & 0xffffffff ))")
  AX_RUN_ID=$id
}

ax_tag_role() {
  case $1 in
    /boot) printf 'esp' ;;
    /) printf 'root' ;;
    /home) printf 'home' ;;
    swap) printf 'swap' ;;
    *) printf 'part' ;;
  esac
}

ax_role_mount() {
  case $1 in
    esp) printf '/boot' ;;
    root) printf '/' ;;
    home) printf '/home' ;;
    swap) printf 'swap' ;;
    *) printf 'unknown' ;;
  esac
}

ax_neutral_name() {
  case $1 in
    /boot) printf 'demiArch ESP' ;;
    /) printf 'demiArch root' ;;
    /home) printf 'demiArch home' ;;
    swap) printf 'demiArch swap' ;;
    *) printf 'demiArch' ;;
  esac
}

ax_tag_name() {
  ax_new_run_id
  printf 'demiarch-%s-%s' "$AX_RUN_ID" "$(ax_tag_role "$1")"
}

# Rename the partitions of a finished install to their neutral role names, so a later
# Advanced run never offers them as leftovers. A failure here is reported, not fatal:
# the install itself has finished.
ax_clear_tags() {
  local line uuid disk role start size type name failed=0
  for line in "${AX_CREATED[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    ax_find_partuuid "$uuid" || continue
    name=$(ax_neutral_name "$role")
    if sfdisk --part-label "$disk" "$AX_FOUND_NUM" "$name" >> "$AX_LOG" 2>&1; then
      ax_log "renamed $AX_FOUND_PART to $name"
    else
      failed=1
      printf 'warning: could not rename %s to %s. The installation itself has finished.\n' "$AX_FOUND_PART" "$name" >&2
      ax_log "could not rename $AX_FOUND_PART"
    fi
  done
  for disk in "${AD_TARGETS[@]}"; do
    blockdev --flushbufs "$disk" >> "$AX_LOG" 2>&1 || true
  done
  udevadm settle >> "$AX_LOG" 2>&1 || true
  return $failed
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
    start=${rest#*start=}; start=${start%% *}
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
      share)
        [[ $m == /boot ]] || ax_fail "only /boot can share a partition"
        ax_check_selected "$m"
        ax_done "kept existing EFI system partition $part for sharing without formatting"
        continue ;;
      format)
        [[ ${AX_CONFIRMED["$part"]:-} == 1 ]] \
          || ax_fail "erasing $part was not confirmed"
        ax_check_selected "$m" ;;
      '')
        if grep -qF "part $part start=" "$AX_SNAPSHOT"; then
          local reused=0 item uuid disk role start size type
          if ax_is_reused "$m"; then
            for item in "${AX_LEFT[@]}"; do
              read -r uuid disk role start size type <<< "$item"
              [[ ${uuid^^} == "${AD_PLAN["$m.reuse"]}" && $role == "$m" ]] || continue
              if ax_find_partuuid "$uuid" && [[ $AX_FOUND_PART == "$part" && $AX_FOUND_DISK == "$disk" \
                && $disk == "${AD_PLAN["$m.disk"]}" && $AX_FOUND_START == "$start" \
                && $AX_FOUND_SIZE == "$size" && ${AX_FOUND_TYPE^^} == "${type^^}" ]]; then
                reused=1
              fi
            done
          fi
          (( reused )) || ax_fail "$part is an existing partition that was not selected for formatting"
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
  if [[ ${AD_PLAN["/boot.action"]:-} != share ]]; then
    mount --mkdir "$boot" /mnt/boot || ax_fail "could not mount $boot at /mnt/boot"
    AX_MOUNTS+=(/mnt/boot)
  fi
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
  ADVANCED_SHARED_ESP=0
  if [[ ${AD_PLAN["/boot.action"]:-} == share ]]; then
    ADVANCED_SHARED_ESP=1
    # Keep both CPU vendors' microcode in the shared-mode directory.
    case " ${PACKAGES[*]} " in *" amd-ucode "*) ;; *) PACKAGES+=(amd-ucode) ;; esac
    case " ${PACKAGES[*]} " in *" intel-ucode "*) ;; *) PACKAGES+=(intel-ucode) ;; esac
  fi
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

# ---------------------------------------------------------------------------
# Cleanup of partitions created by a failed run, and leftovers of a crashed run.
#
# Created partitions are identified only by the PARTUUID recorded when they were
# created, never by number or label. The record is kept in AX_CREATED and in a
# small state file:
#   - on the new EFI system partition, which survives a reboot or power loss, so
#     the next Advanced run can find leftovers after a crash;
#   - under /run, which covers a failure or crash before the new ESP is mounted
#     in the same boot, but is lost on reboot.
# The state file also lists the partitions that existed before the run, so a
# later run can check that none of them changed before touching leftovers.

ax_state_root() {
  if ax_test_hook && [[ -n $AD_ROOT ]]; then printf '%s' "$AD_ROOT"; fi
}

ax_run_state() {
  printf '%s/run/demiarch-advanced/created\n' "$(ax_state_root)"
}

# Mock tests cannot mount, so each ESP's files live in a directory named by its PARTUUID.
ax_mock_esp_state() {
  printf '%s/demiarch-advanced-esp/%s/%s\n' "$AD_ROOT" "${1^^}" "$AX_STATE_NAME"
}

ax_disk_identity() {
  local dev=$1
  printf '%s %s\n' "${AD_DEV["$dev.serial"]:-}" "${AD_DEV["$dev.ptuuid"]^^}"
}

# Write the state for AX_CREATED to stdout.
ax_state_text() {
  local line kind dev rest disk esp_uuid=''
  for line in "${AX_CREATED[@]}"; do
    [[ ${line#* } == *" /boot "* ]] || continue
    esp_uuid=${line%% *}
  done
  printf 'demiarch-advanced-created 1\n'
  printf 'time %s\n' "$(date -Iseconds)"
  printf 'esp %s\n' "$esp_uuid"
  for disk in "${AD_TARGETS[@]}"; do
    printf 'disk %s %s\n' "$disk" "$(ax_disk_identity "$disk")"
  done
  for line in "${AX_CREATED[@]}"; do printf 'new %s\n' "$line"; done
  local end
  while read -r kind dev rest; do
    [[ $kind == part ]] || continue
    disk=${AD_DEV["$dev.owner"]:-}
    end=${rest#*end=}; end=${end%% *}
    start=${rest#*start=}; start=${start%% *}
    printf 'old %s %s %s %s %s\n' "$disk" "${AD_DEV["$dev.partuuid"]^^}" \
      "${start}" "${end}" "${AD_PART["$dev.type"]}"
  done < "$AX_SNAPSHOT"
}

ax_write_run_state() {
  local file dir
  file=$(ax_run_state)
  dir=${file%/*}
  mkdir -p -- "$dir" 2>/dev/null || return 0
  ax_state_text > "$file" 2>/dev/null || true
}

# Copy the state onto the new ESP once it is mounted at /mnt/boot.
ax_write_esp_state() {
  local line uuid='' target
  for line in "${AX_CREATED[@]}"; do
    [[ $line == *" /boot "* ]] && uuid=${line%% *}
  done
  [[ -n $uuid ]] || return 0
  if ax_test_hook && [[ -n $AD_ROOT ]]; then
    target=$(ax_mock_esp_state "$uuid")
    mkdir -p -- "${target%/*}" || return 0
  else
    mountpoint -q /mnt/boot || return 0
    target=/mnt/boot/$AX_STATE_NAME
  fi
  ax_state_text > "$target" 2>/dev/null || ax_log "could not write the state file to the new ESP"
  ax_write_run_state
}

# Fresh and reused installs share this cleanup. The first call happens while the
# target is still mounted; the second is after the system installer has returned.
ax_forget_state() {
  local line uuid='' file dir cleanup_failed=0
  (( ${#AX_CREATED[@]} || AX_REUSE )) || return 0
  file=$(ax_run_state)
  rm -f -- "$file" 2>/dev/null || true
  if [[ -e $file || -L $file ]]; then
    printf 'warning: could not remove the installation state file %s.\n' "$file" >&2
    cleanup_failed=1
  fi
  for line in "${AX_CREATED[@]}" "${AX_LEFT[@]}"; do
    [[ $line == *" /boot "* ]] && uuid=${line%% *}
  done
  [[ -n $uuid ]] || return "$cleanup_failed"
  (( ! AX_ESP_FORGOTTEN )) || return "$cleanup_failed"
  file=''
  dir=''
  if ax_test_hook && [[ -n $AD_ROOT ]]; then
    file=$(ax_mock_esp_state "$uuid")
  elif mountpoint -q /mnt/boot; then
    file=/mnt/boot/$AX_STATE_NAME
  elif ax_find_partuuid "$uuid"; then
    # The system installer has already unmounted the target: reopen only our ESP.
    dir=$(mktemp -d) || dir=''
    if [[ -n $dir ]]; then
      if mount -t vfat -o rw,nosuid,nodev,noexec -- "$AX_FOUND_PART" "$dir" >> "$AX_LOG" 2>&1; then
        file=$dir/$AX_STATE_NAME
      else
        rmdir -- "$dir" 2>/dev/null || true
        dir=''
      fi
    fi
  fi
  if [[ -n $file ]]; then
    rm -f -- "$file" 2>/dev/null || true
    if [[ -e $file || -L $file ]]; then
      cleanup_failed=1
    else
      if ! { ax_test_hook && [[ -n $AD_ROOT ]]; }; then
        sync -f -- "${file%/*}" >> "$AX_LOG" 2>&1 || cleanup_failed=1
      fi
      AX_ESP_FORGOTTEN=1
    fi
  else
    cleanup_failed=1
  fi
  if [[ -n $dir ]]; then
    if ! umount -- "$dir" 2>/dev/null; then
      umount -l -- "$dir" 2>/dev/null || true
      cleanup_failed=1
    fi
    rmdir -- "$dir" 2>/dev/null || true
  fi
  if [[ -z $file ]] || [[ -e $file || -L $file ]]; then
    printf 'warning: could not remove %s from the EFI system partition.\n' "$AX_STATE_NAME" >&2
    ax_log "could not remove ESP state file for PARTUUID $uuid"
  fi
  return "$cleanup_failed"
}

# Record the partitions that exist now on the target disks but were not in the review snapshot.
ax_record_created() {
  local disk num start size type uuid role m
  AX_CREATED=()
  for disk in "${AD_TARGETS[@]}"; do
    [[ -z ${AX_BLANK_PENDING[$disk]:-} ]] || continue
    ax_table_entries "$disk" || continue
    while read -r num start size type uuid; do
      [[ -n $uuid ]] || continue
      grep -qi " partuuid=$uuid " "$AX_SNAPSHOT" && continue
      role=unknown
      for m in "${AD_MOUNTS[@]}"; do
        if [[ -z ${AD_PLAN["$m.action"]:-} && ${AD_PLAN["$m.disk"]:-} == "$disk" \
          && ${AD_PLAN["$m.start"]:-} == "$start" ]]; then
          role=$m
        fi
      done
      AX_CREATED+=("$uuid $disk $role $start $size $type")
    done <<< "$AX_ENTRIES"
  done
  if (( ${#AX_CREATED[@]} )); then
    ax_write_run_state
    ax_done "recorded the PARTUUIDs of the new partitions"
  fi
}

# Find the partition with PARTUUID $1. Sets AX_FOUND_* or returns 1.
ax_find_partuuid() {
  local want=${1^^} disk num start size type uuid
  AX_FOUND_DISK='' AX_FOUND_NUM='' AX_FOUND_PART=''
  local -a search=("${AD_DISKS[@]}")
  # AD_DISKS can be empty after later probes; the recorded disks are always known.
  local item
  for item in "${AX_CREATED[@]}" "${AX_LEFT[@]}"; do
    read -r _ disk _ <<< "$item"
    [[ " ${search[*]} " == *" $disk "* ]] || search+=("$disk")
  done
  for disk in "${AD_TARGETS[@]}"; do
    [[ " ${search[*]} " == *" $disk "* ]] || search+=("$disk")
  done
  for disk in "${search[@]}"; do
    [[ -n $disk ]] || continue
    ax_table_entries "$disk" || continue
    while read -r num start size type uuid; do
      [[ ${uuid^^} == "$want" ]] || continue
      AX_FOUND_DISK=$disk
      AX_FOUND_NUM=$num
      AX_FOUND_PART=$(adv_partname "$disk" "$num")
      AX_FOUND_START=$start AX_FOUND_SIZE=$size AX_FOUND_TYPE=$type
      return 0
    done <<< "$AX_ENTRIES"
  done
  return 1
}

# Check the partitions that existed before, given "old disk partuuid start end type" lines.
# Prints the problem and returns 1 when one changed or an unknown partition appeared.
ax_check_old() {
  local list=$1 disk puuid start end type num n s z t u line
  local -a disks=()
  while read -r disk puuid start end type extra; do
    if [[ $disk == old ]]; then
      disk=$puuid; puuid=$start; start=$end; end=$type; type=$extra
    fi
    [[ -n $disk ]] || continue
    [[ " ${disks[*]} " == *" $disk "* ]] || disks+=("$disk")
    ax_table_entries "$disk" || { printf 'cannot read the partition table of %s\n' "$disk"; return 1; }
    line=''
    while read -r n s z t u; do
      [[ ${u^^} == "${puuid^^}" ]] && line="$n $s $z $t $u"
    done <<< "$AX_ENTRIES"
    if [[ -z $line ]]; then
      printf 'existing partition with PARTUUID %s changed: it is missing from %s\n' "$puuid" "$disk"
      return 1
    fi
    read -r n s z t u <<< "$line"
    if [[ $s != "$start" || $((s + z)) != "$end" || ${t^^} != "${type^^}" ]]; then
      printf 'existing partition with PARTUUID %s on %s changed\n' "$puuid" "$disk"
      return 1
    fi
  done <<< "$list"
  return 0
}

# Every partition on the disks in $2 must be listed in $1 (old) or $3 (created PARTUUIDs).
ax_check_no_unknown() {
  local old=$1 disk n s z t u
  shift
  local created=" $* "
  for disk in "${AX_CHECK_DISKS[@]}"; do
    ax_table_entries "$disk" || { printf 'cannot read the partition table of %s\n' "$disk"; return 1; }
    while read -r n s z t u; do
      [[ -n $u ]] || continue
      [[ $created == *" ${u^^} "* ]] && continue
      grep -qi "^\(old \)\?$disk ${u^^} " <<< "$old" && continue
      printf 'unexpected partition with PARTUUID %s on %s\n' "$u" "$disk"
      return 1
    done <<< "$AX_ENTRIES"
  done
  return 0
}

# Remove the partitions this run created, after unmounting this run's mounts.
# Returns nonzero when it stopped without removing everything.
ax_remove_created() {
  local line uuid disk role start size type problem
  local -a removed=() ids=() wipe_failed=()
  if (( ${#AX_CREATED[@]} == 0 )); then
    ax_record_created
  fi
  (( ${#AX_CREATED[@]} )) || return 0
  ax_unmount_own
  # Refresh the disk list so the tables can be read.
  ax_probe_partitions_quiet || true
  local old=''
  if (( AX_LEFT_TAGS )); then
    # Leftovers found from their GPT tags alone: every other partition on their disks
    # existed independently of that run and must stay unchanged.
    old=$AX_LEFT_OLD
  elif [[ -n $AX_LEFT_OLD && -n $AX_LEFT_STATE ]]; then
    # Removing leftovers of an earlier run: use the partitions it recorded as existing.
    old=$(grep '^old ' -- "$AX_LEFT_STATE" || true)
  else
    old=$(ax_state_text | grep '^old ' || true)
  fi
  AX_CHECK_DISKS=()
  for line in "${AX_CREATED[@]}"; do
    disk=$(awk '{print $2}' <<< "$line")
    [[ " ${AX_CHECK_DISKS[*]} " == *" $disk "* ]] || AX_CHECK_DISKS+=("$disk")
    ids+=("$(awk '{print toupper($1)}' <<< "$line")")
  done
  if ! problem=$(ax_check_old "$old") || ! problem=$(ax_check_no_unknown "$old" "${ids[@]}"); then
    printf '\nerror: cleanup stopped: %s\n' "$problem" >&2
    printf 'No partition was removed. The partitions created by this run are still listed in %s.\n' "$(ax_run_state)" >&2
    ax_log "cleanup stopped: $problem"
    return 1
  fi
  for line in "${AX_CREATED[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    if ! ax_find_partuuid "$uuid"; then
      printf 'The partition with PARTUUID %s (%s) is already gone.\n' "$uuid" "$role" >&2
      continue
    fi
    if [[ $AX_FOUND_DISK != "$disk" || $AX_FOUND_START != "$start" || $AX_FOUND_SIZE != "$size" \
      || ${AX_FOUND_TYPE^^} != "${type^^}" ]]; then
      printf '\nerror: cleanup stopped: the partition with PARTUUID %s is no longer where this run created it\n' "$uuid" >&2
      printf 'Nothing further was removed.\n' >&2
      return 1
    fi
    # Deleting the table entry leaves the filesystem signature in the freed space, and the
    # next run then refuses to plan into it. Clear the signatures first, but only on a
    # partition recorded as created by this run (or an identity-verified leftover of an
    # earlier run) and confirmed above to be exactly where it was recorded.
    if ! wipefs -a -- "$AX_FOUND_PART" >> "$AX_LOG" 2>&1; then
      wipe_failed+=("$uuid ($role)")
      printf '\nwarning: could not clear the signatures on %s (PARTUUID %s); it is removed anyway, but a leftover signature may stop the next run from planning into that space.\n' "$AX_FOUND_PART" "$uuid" >&2
      ax_log "could not clear signatures on $AX_FOUND_PART (PARTUUID $uuid)"
    fi
    if ! sfdisk --delete "$disk" "$AX_FOUND_NUM" >> "$AX_LOG" 2>&1; then
      printf '\nerror: cleanup stopped: could not remove the partition with PARTUUID %s\n' "$uuid" >&2
      printf 'Nothing further was removed.\n' >&2
      return 1
    fi
    removed+=("$uuid ($role)")
    udevadm settle >> "$AX_LOG" 2>&1 || true
  done
  if ! problem=$(ax_check_old "$old"); then
    printf '\nerror: cleanup stopped after removal: %s\n' "$problem" >&2
    return 1
  fi
  if (( ${#removed[@]} )); then
    printf 'Removed the partitions created by this failed run:\n' >&2
    for line in "${removed[@]}"; do printf '  PARTUUID %s\n' "$line" >&2; done
  else
    printf 'None of the partitions created by this failed run is still present.\n' >&2
  fi
  printf 'Every partition that existed before this run is unchanged.\n' >&2
  if (( ${#wipe_failed[@]} )); then
    printf 'The signatures could not be cleared before removal on:\n' >&2
    for line in "${wipe_failed[@]}"; do printf '  PARTUUID %s\n' "$line" >&2; done
  fi
  ax_log "removed created partitions: ${removed[*]}"
  (( ${#wipe_failed[@]} == 0 )) || ax_log "signatures not cleared before removal: ${wipe_failed[*]}"
  rm -f -- "$(ax_run_state)" 2>/dev/null || true
  for line in "${AX_CREATED[@]}"; do
    [[ $line == *" /boot "* ]] || continue
    ax_drop_esp_state "${line%% *}"
  done
  AX_CREATED=()
  return 0
}

# Drop the state file of the new ESP with PARTUUID $1 after its partitions were removed.
ax_drop_esp_state() {
  local uuid=$1 dir
  if ax_test_hook && [[ -n $AD_ROOT ]]; then
    rm -f -- "$(ax_mock_esp_state "$uuid")" 2>/dev/null || true
    return 0
  fi
  ax_find_partuuid "$uuid" || return 0
  dir=$(mktemp -d) || return 0
  if mount -- "$AX_FOUND_PART" "$dir" 2>/dev/null; then
    rm -f -- "$dir/$AX_STATE_NAME" 2>/dev/null || true
    umount -- "$dir" 2>/dev/null || true
  fi
  rmdir -- "$dir" 2>/dev/null || true
}

# Re-read the block device list without failing the caller.
ax_probe_partitions_quiet() {
  local i
  # Shared with the planner.
  # shellcheck disable=SC2034
  local d
  for d in "${AD_DISKS[@]}"; do unset "AD_DISK[$d.seen]"; done
  AD_DISKS=() AD_DEVICES=() AD_DEV=()
  adv_run lsblk -J -b -o NAME,PATH,KNAME,TYPE,SIZE,LOG-SEC,MAJ:MIN,MODEL,SERIAL,TRAN,RO,RM,PTTYPE,PTUUID,PARTTYPE,PARTUUID,PARTN,PARTLABEL,START,FSTYPE,UUID,LABEL,MOUNTPOINTS
  (( AD_RC == 0 )) || return 1
  adv_load_json "$AD_OUT" "lsblk output"
  i=0
  while [[ -n ${AD_JT[".blockdevices[$i]"]:-} ]]; do
    adv_walk_lsblk ".blockdevices[$i]" '' ''
    i=$((i + 1))
  done
}

# Read a state file into AX_STATE_* arrays. Returns 1 if it is not a state file.
ax_parse_state() {
  local file=$1 key rest
  AX_STATE_DISKS=() AX_STATE_NEW=() AX_STATE_OLD=()
  [[ -r $file ]] || return 1
  [[ $(head -n 1 -- "$file") == 'demiarch-advanced-created 1' ]] || return 1
  while read -r key rest; do
    case $key in
      disk) AX_STATE_DISKS+=("$rest") ;;
      new) AX_STATE_NEW+=("$rest") ;;
      old) AX_STATE_OLD+=("$rest") ;;
    esac
  done < "$file"
  (( ${#AX_STATE_NEW[@]} ))
}

# The recorded disk identity must match the disk that holds the recorded partitions now.
ax_state_disk_matches() {
  local line disk serial ptuuid uuid found
  for line in "${AX_STATE_DISKS[@]}"; do
    read -r disk serial ptuuid <<< "$line"
    found=0
    for uuid in "${AX_STATE_NEW[@]}"; do
      [[ $(awk '{print $2}' <<< "$uuid") == "$disk" ]] || continue
      ax_find_partuuid "${uuid%% *}" || continue
      found=1
      if [[ "$(ax_disk_identity "$AX_FOUND_DISK")" != "$serial $ptuuid" ]]; then
        return 1
      fi
    done
    (( found )) || return 2
  done
  return 0
}

# Look for a state file from an earlier run: under /run, then on EFI system partitions.
ax_find_leftovers() {
  local file dev dir
  AX_LEFT=() AX_LEFT_STATE='' AX_LEFT_OLD=''
  file=$(ax_run_state)
  local -a candidates=()
  [[ -r $file ]] && candidates+=("$file")
  if ax_test_hook && [[ -n $AD_ROOT ]]; then
    if [[ -d $AD_ROOT/demiarch-advanced-esp ]]; then
      while IFS= read -r file; do
        [[ -r $file ]] && candidates+=("$file")
      done < <(find "$AD_ROOT/demiarch-advanced-esp" -mindepth 2 -maxdepth 2 -name "$AX_STATE_NAME" 2>/dev/null | sort)
    fi
  else
    dir=$(mktemp -d) || return 0
    for dev in "${AD_DEVICES[@]}"; do
      [[ ${AD_DEV["$dev.type"]:-} == part ]] || continue
      [[ ${AD_DEV["$dev.parttype"]^^} == C12A7328-F81F-11D2-BA4B-00A0C93EC93B ]] || continue
      [[ -z ${AD_DEV["$dev.busy"]:-} ]] || continue
      mount -o ro -- "$dev" "$dir" 2>/dev/null || continue
      if [[ -r $dir/$AX_STATE_NAME ]]; then
        cp -- "$dir/$AX_STATE_NAME" "$AX_TMP_LEFT/${dev##*/}" 2>/dev/null && candidates+=("$AX_TMP_LEFT/${dev##*/}")
      fi
      umount -- "$dir" 2>/dev/null || true
    done
    rmdir -- "$dir" 2>/dev/null || true
  fi
  for file in "${candidates[@]}"; do
    ax_parse_state "$file" || continue
    local rc=0
    ax_state_disk_matches || rc=$?
    if (( rc == 1 )); then
      printf 'warning: ignoring %s: it was written for a different disk.\n' "$AX_STATE_NAME" >&2
      continue
    fi
    (( rc == 2 )) && continue
    AX_LEFT=("${AX_STATE_NEW[@]}")
    AX_LEFT_OLD=$(printf '%s\n' "${AX_STATE_OLD[@]}")
    AX_LEFT_STATE=$file
    return 0
  done
  return 0
}

# Find leftovers from the GPT partition names, which survive a power loss even when the
# state files were never written. Only names demiarch-<8 hex>-<role> count, and only when
# they all carry one run id. Untagged partitions and other names are never leftovers.
# Check that partitions identified only by GPT tags have the layout this installer creates.
# Explicit starting sectors can leave gaps, so the partitions need not be contiguous.
ax_tagged_sanity() {
  local line uuid disk role start size type expected ss align bytes n s z t u
  local -A roles=()
  local espdisk='' rootdisk=''
  AX_PROBLEM=''
  for line in "$@"; do
    read -r uuid disk role start size type <<< "$line"
    case $role in
      /boot) expected=C12A7328-F81F-11D2-BA4B-00A0C93EC93B; espdisk=$disk ;;
      /) expected=0FC63DAF-8483-4772-8E79-3D69D8477DE4; rootdisk=$disk ;;
      /home) expected=0FC63DAF-8483-4772-8E79-3D69D8477DE4 ;;
      swap) expected=0657FD6D-A4AB-43C4-84E5-0933C84B4F4F ;;
      *) AX_PROBLEM="the partition with PARTUUID $uuid has an unknown role"; return 1 ;;
    esac
    if [[ ${type^^} != "$expected" ]]; then
      AX_PROBLEM="the type of PARTUUID $uuid does not match its role $role"; return 1
    fi
    if [[ -n ${roles["$role"]:-} ]]; then
      AX_PROBLEM="more than one partition has the role $role"; return 1
    fi
    roles["$role"]=1
    if [[ " ${AD_TARGETS[*]} " != *" $disk "* ]] \
       || [[ -n ${AD_REQ["$role.disk"]:-} && ${AD_REQ["$role.disk"]} != "$disk" ]]; then
      AX_PROBLEM="the partition with PARTUUID $uuid ($role) is not on the disk selected for $role"; return 1
    fi
    ss=${AD_DISK["$disk.ss"]:-}
    if ! adv_is_uint "$start" || ! adv_is_uint "$size" || [[ $ss != 512 && $ss != 4096 ]]; then
      AX_PROBLEM="the partition with PARTUUID $uuid has an invalid location"; return 1
    fi
    align=$((1048576 / ss)) bytes=$((size * ss))
    adv_minimum "$role"
    if (( start % align != 0 || size == 0 || bytes < AD_MIN )) \
       || (( start < AD_DISK["$disk.first"] || start + size - 1 > AD_DISK["$disk.last"] )) \
       || { [[ $role == /boot ]] && (( bytes != 1073741824 )); }; then
      AX_PROBLEM="the partition with PARTUUID $uuid ($role) has an unexpected start or size"; return 1
    fi
    if ! ax_table_entries "$disk"; then
      AX_PROBLEM="cannot read the partition table of $disk"; return 1
    fi
    while read -r n s z t u; do
      [[ -n $u && ${u^^} != "${uuid^^}" ]] || continue
      if (( start < s + z && s < start + size )); then
        AX_PROBLEM="the partition with PARTUUID $uuid overlaps another partition"; return 1
      fi
    done <<< "$AX_ENTRIES"
  done
  if [[ -n $espdisk && -n $rootdisk && $espdisk != "$rootdisk" ]]; then
    AX_PROBLEM="the EFI system partition and root are on different disks"; return 1
  fi
  return 0
}

ax_mock_completed() {
  printf '%s/demiarch-advanced-completed/%s' "$AD_ROOT" "${1^^}"
}

# Called before the finished system is unmounted. These markers are independent of the
# GPT names, so a failed final rename cannot turn a completed install into leftovers.
ax_mark_completed() {
  local line uuid disk role start size type target content runid mountpoint_dir
  local -a targets=()
  AX_MARKED=1
  # The system is installed: a later error must not delete it.
  AX_SKIP_CLEANUP=1
  (( ${#AX_CREATED[@]} )) || return 0

  # Reused partitions retain the tags of the run that created them.
  runid=${AX_RUN_ID:-}
  for line in "${AX_CREATED[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    if ax_table_names "$disk"; then
      target=$(awk -v u="${uuid^^}" '$1 == u { print $2; exit }' <<< "$AX_NAMES")
      if [[ $target =~ ^demiarch-([0-9a-f]{8})- ]]; then
        runid=${BASH_REMATCH[1]}
      fi
    fi
  done
  content="demiarch-advanced-completed 1"$'\n'"run $runid"$'\n'
  for line in "${AX_CREATED[@]}"; do
    uuid=${line%% *}
    content+="part ${uuid^^}"$'\n'
  done

  if ax_test_hook && [[ -n $AD_ROOT ]]; then
    for line in "${AX_CREATED[@]}"; do
      read -r uuid disk role start size type <<< "$line"
      [[ $role != swap ]] || continue
      target=$(ax_mock_completed "$uuid")
      mkdir -p -- "${target%/*}" 2>/dev/null || true
      targets+=("$target")
    done
  else
    # Only partitions created by this run (or reused leftovers) receive completion markers.
    # Existing partitions, whether kept or formatted, are left unmarked.
    for line in "${AX_CREATED[@]}"; do
      read -r uuid disk role start size type <<< "$line"
      case $role in
        /) mountpoint_dir=/mnt target=/mnt/etc/demiarch-advanced-run ;;
        /boot) mountpoint_dir=/mnt/boot target=/mnt/boot/.demiarch-advanced-run ;;
        /home) mountpoint_dir=/mnt/home target=/mnt/home/.demiarch-advanced-run ;;
        *) continue ;;
      esac
      if mountpoint -q "$mountpoint_dir"; then
        targets+=("$target")
      else
        printf 'warning: cannot write the completion marker: %s is not mounted.\n' "$mountpoint_dir" >&2
      fi
    done
  fi

  for target in "${targets[@]}"; do
    if [[ ! -L $target ]] && printf '%s' "$content" > "$target" 2>/dev/null \
       && sync -f -- "$target" >> "$AX_LOG" 2>&1; then
      ax_log "wrote completion marker $target"
    else
      printf 'warning: could not write the completion marker %s.\n' "$target" >&2
      ax_log "could not write completion marker $target"
    fi
  done
  return 0
}

# Inspect a read-only mounted filesystem for signs of an installed system.
# Tests use the same directory layout in a mock filesystem.
ax_inspect_installed() {
  local dir=$1 role=$2 base hit
  AX_OS=0 AX_BOOT=0
  case $role in
    /)
      for base in "$dir/@" "$dir"; do
        if [[ ! -L $base && ! -L $base/etc ]] &&
           { [[ -e $base/etc/os-release || -L $base/etc/os-release ]]; }; then
          AX_OS=1
        fi
        if [[ ! -L $base && ! -L $base/usr && ! -L $base/usr/lib ]] &&
           { [[ -e $base/usr/lib/os-release || -L $base/usr/lib/os-release ]]; }; then
          AX_OS=1
        fi
      done ;;
    /boot)
      # An interrupted install has only its state file, kernels and initramfs here.
      # Empty EFI directories can exist briefly between creating them and copying files.
      hit=$(find "$dir" -mindepth 1 -maxdepth 6 \( -type f -o -type l \) \( \
          -ipath "$dir/EFI/*" -o -ipath "$dir/loader/entries/*" \
          -o -ipath "$dir/limine.conf" -o -ipath "$dir/limine.cfg" \
          -o -ipath "$dir/boot/limine.conf" -o -ipath "$dir/boot/grub/*" \) \
          -print -quit 2>/dev/null) || return 1
      [[ -z $hit ]] || AX_BOOT=1
      if [[ -L $dir/EFI || -L $dir/loader ]]; then AX_BOOT=1; fi ;;
  esac
  return 0
}

# Read the completion marker of one partition, read-only.
# Sets AX_MARK to none or found. Returns 1 if it cannot tell.
ax_read_completion() {
  local uuid=$1 part=$2 role=$3 dir file fs marker rc=0 opts=ro,nosuid,nodev,noexec
  AX_MARK=none AX_MARK_TEXT='' AX_OS=0 AX_BOOT=0
  if [[ -n ${AD_ROOT:-} ]]; then
    ax_test_hook || return 1
    if [[ -d $AD_ROOT/demiarch-advanced-content/${uuid^^} ]]; then
      ax_inspect_installed "$AD_ROOT/demiarch-advanced-content/${uuid^^}" "$role" || return 1
    fi
    file=$(ax_mock_completed "$uuid")
    if [[ -e $file || -L $file ]]; then
      AX_MARK=found
      AX_MARK_TEXT=$(cat -- "$file" 2>/dev/null || true)
    fi
    return 0
  fi
  adv_blkid "$part" || return 1
  (( AD_B_FOUND )) || return 0
  fs=${AD_B[TYPE]:-}
  case $role:$fs in
    /boot:vfat) marker=.demiarch-advanced-run ;;
    /:btrfs) marker=@/etc/demiarch-advanced-run; opts+=,subvolid=5 ;;
    /home:btrfs) marker=.demiarch-advanced-run ;;
    swap:swap) return 0 ;;
    *) return 1 ;;
  esac
  [[ -z ${AD_DEV["$part.busy"]:-} ]] || return 1
  dir=$(mktemp -d) || return 1
  if ! mount -t "$fs" -o "$opts" -- "$part" "$dir" 2>/dev/null; then
    rmdir -- "$dir" 2>/dev/null || true
    return 1
  fi
  file=$dir/$marker
  if [[ $role == / ]] && { [[ -L $dir/@ || -L $dir/@/etc ]]; }; then
    rc=1
  elif [[ -e $file || -L $file ]]; then
    AX_MARK=found
    if [[ -f $file && ! -L $file ]]; then
      AX_MARK_TEXT=$(head -c 4096 -- "$file" 2>/dev/null || true)
    fi
  fi
  ax_inspect_installed "$dir" "$role" || rc=1
  if ! umount -- "$dir" 2>/dev/null; then
    umount -l -- "$dir" 2>/dev/null || true
    rc=1
  fi
  rmdir -- "$dir" 2>/dev/null || true
  return "$rc"
}

# A candidate group is a finished install when:
#   - any of its partitions has our completion marker; or
#   - its ESP, or a related demiArch ESP that was already renamed, has a bootloader; or
#   - its root has /etc/os-release and there is no still-tagged ESP for the same run.
# pacstrap installs /etc/os-release before the bootloader. A run is therefore still
# recoverable when there is no completion marker, no bootloader, and its ESP remains
# tagged. Read-only inspection never changes these partitions.
ax_guard_completed() {
  local line uuid disk role start size type dev unsafe='' found=0 need_swap=0 other
  local AX_ANY_OS=0 AX_ANY_BOOT=0
  for line in "$@"; do
    read -r uuid disk role start size type <<< "$line"
    if ! ax_find_partuuid "$uuid"; then
      unsafe=$uuid
      continue
    fi
    dev=$AX_FOUND_PART
    [[ $role != swap ]] || need_swap=1
    if ! ax_read_completion "$uuid" "$dev" "$role"; then
      unsafe=$dev
    fi
    [[ $AX_MARK != found ]] || found=1
    (( ! AX_OS )) || AX_ANY_OS=1
    (( ! AX_BOOT )) || AX_ANY_BOOT=1
  done

  # Swap cannot hold a marker. If only swap kept its tag after a partial rename,
  # look for the corresponding completion marker on demiArch EFI system partitions.
  if (( ! found && need_swap )); then
    for dev in "${AD_DEVICES[@]}"; do
      [[ ${AD_DEV["$dev.type"]:-} == part ]] || continue
      [[ ${AD_DEV["$dev.parttype"]^^} == C12A7328-F81F-11D2-BA4B-00A0C93EC93B ]] || continue
      uuid=${AD_DEV["$dev.partuuid"]^^}
      [[ -n $uuid ]] || continue
      if [[ -z ${AD_ROOT:-} ]]; then
        adv_blkid "$dev" || continue
        [[ ${AD_B[LABEL]:-} == DEMIARCH ]] || continue
      fi
      if ! ax_read_completion "$uuid" "$dev" /boot; then
        unsafe=$dev
        continue
      fi
      [[ $AX_MARK == found ]] || continue
      for other in "$@"; do
        uuid=${other%% *}
        if grep -qxF "part ${uuid^^}" <<< "$AX_MARK_TEXT"; then
          found=1
        fi
      done
    done
  fi
  if (( ! found )); then
    local esp_seen=0 unfinished_esp=0 related_final=0 label runid disk_list d n s z t u
    local -a related_runids=() related_disks=() seen_disks=()
    local root_disks='' entries names related id matches
    for line in "$@"; do
      read -r uuid disk role start size type <<< "$line"
      [[ " ${related_disks[*]} " == *" $disk "* ]] || related_disks+=("$disk")
      [[ $role != / ]] || root_disks+=" $disk"
      if ax_table_names "$disk"; then
        label=$(awk -v u="${uuid^^}" '$1 == u { $1 = ""; sub(/^ /, ""); print; exit }' <<< "$AX_NAMES")
      else
        unsafe=$disk
        label=''
      fi
      if [[ $label =~ ^demiarch-([0-9a-f]{8})- ]]; then
        runid=${BASH_REMATCH[1]}
        [[ " ${related_runids[*]} " == *" $runid "* ]] || related_runids+=("$runid")
      fi
      if [[ $role == /boot ]]; then
        esp_seen=1
        if [[ $label =~ ^demiarch-[0-9a-f]{8}-esp$ ]]; then unfinished_esp=1; else related_final=1; fi
      fi
    done

    # The final rename starts with the ESP. If only another partition still has its
    # tag, look at the ESP that belongs to the same demiArch installation.
    if (( ! esp_seen && ! AX_ANY_BOOT )); then
      if (( AX_ANY_OS )); then
        disk_list=$root_disks
      else
        disk_list="${related_disks[*]} ${AD_DISKS[*]}"
      fi
      for d in $disk_list; do
        if [[ " ${seen_disks[*]} " == *" $d "* ]]; then continue; fi
        seen_disks+=("$d")
        if ! ax_table_entries "$d" || ! ax_table_names "$d"; then
          unsafe=$d
          continue
        fi
        entries=$AX_ENTRIES names=$AX_NAMES
        while read -r n s z t u; do
          [[ -n $u && ${t^^} == C12A7328-F81F-11D2-BA4B-00A0C93EC93B ]] || continue
          label=$(awk -v u="${u^^}" '$1 == u { $1 = ""; sub(/^ /, ""); print; exit }' <<< "$names")
          related=0
          [[ $label != 'demiArch ESP' ]] || related=1
          for id in "${related_runids[@]}"; do
            [[ $label != "demiarch-$id-esp" ]] || related=1
          done
          (( related )) || continue
          dev=$(adv_partname "$d" "$n")
          if ! ax_read_completion "$u" "$dev" /boot; then
            unsafe=$dev
            continue
          fi
          if [[ $AX_MARK == found ]]; then
            matches=0
            for other in "$@"; do
              uuid=${other%% *}
              if grep -qxF "part ${uuid^^}" <<< "$AX_MARK_TEXT"; then matches=1; fi
            done
            if (( matches )); then
              found=1
            elif grep -q '^part ' <<< "$AX_MARK_TEXT"; then
              # This ESP belongs to a different completed installation.
              continue
            fi
          fi
          (( ! AX_BOOT )) || AX_ANY_BOOT=1
          if [[ $label =~ ^demiarch-[0-9a-f]{8}-esp$ ]]; then
            unfinished_esp=1
          else
            related_final=1
          fi
        done < <(printf '%s\n' "$entries")
      done
    fi
    (( ! AX_ANY_BOOT )) || found=1
    if (( AX_ANY_OS )) && { (( ! unfinished_esp )) || (( related_final )); }; then
      found=1
    fi
  fi

  if (( found )); then
    printf '\nThis looks like a finished install. Its partitions are not offered for removal or reuse:\n'
    ax_show_leftovers "$@"
    if [[ -n ${AX_TMP_LEFT:-} ]]; then rm -rf -- "$AX_TMP_LEFT"; fi
    adv_die "the partitions above hold a finished install; choose another disk or inspect them manually"
  fi
  if [[ -n $unsafe ]]; then
    printf 'warning: could not verify that the earlier Advanced install on %s is unfinished; its partitions are not offered for removal or reuse. Nothing was touched.\n' "$unsafe" >&2
    return 1
  fi
  return 0
}

ax_show_leftovers() {
  local line uuid disk role start size type part label fs human ss
  local -a shown=("${AX_LEFT[@]}")
  (( $# == 0 )) || shown=("$@")
  for line in "${shown[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    ax_find_partuuid "$uuid" || adv_die "leftover partition $uuid disappeared"
    part=$AX_FOUND_PART
    label=''
    if ax_table_names "$AX_FOUND_DISK"; then
      label=$(awk -v u="${uuid^^}" '$1 == u { $1 = ""; sub(/^ /, ""); print; exit }' <<< "$AX_NAMES")
    fi
    fs=unknown
    if adv_blkid "$part"; then
      if (( AD_B_FOUND )); then fs=${AD_B[TYPE]:-unknown}; else fs='none detected'; fi
    fi
    ss=${AD_DISK["$disk.ss"]:-512}
    human=$(awk -v s="$size" -v ss="$ss" 'BEGIN {
      b = s * ss
      if (b >= 1073741824) { v = b / 1073741824; u = "GiB" }
      else if (b >= 1048576) { v = b / 1048576; u = "MiB" }
      else if (b >= 1024) { v = b / 1024; u = "KiB" }
      else { v = b; u = "B" }
      if (v == int(v)) printf "%d %s", v, u
      else printf "%.1f %s", v, u
    }')
    printf '  %s  PARTUUID %s  (%s)  %s  GPT label "%s"  filesystem %s\n' \
      "$part" "$uuid" "$role" "$human" "$(adv_clean "${label:-none}")" "$(adv_clean "$fs")"
  done
}

# GPT partition names of a disk, as "partuuid name" lines. The name is last and may contain spaces.
ax_table_names() {
  local disk=$1
  AX_NAMES=''
  adv_run sfdisk --json "$disk"
  (( AD_RC == 0 )) || return 1
  adv_load_json "$AD_OUT" "the partition table of $disk"
  local i=0 b
  while [[ -n ${AD_JT[".partitiontable.partitions[$i]"]:-} ]]; do
    b=".partitiontable.partitions[$i]"
    AX_NAMES+="${AD_J["$b.uuid"]^^} ${AD_J["$b.name"]:-}"$'\n'
    i=$((i + 1))
  done
}

ax_find_tagged_leftovers() {
  local disk num start size type uuid name runid role
  local -a found=() runs=() ids=() disks=() old=()
  AX_LEFT_TAGS=0 AX_LEFT_REJECTED=0
  local i
  local -a run_lines=() remaining=() remaining_runs=() subset=()
  for disk in "${AD_TARGETS[@]}"; do
    ax_table_entries "$disk" || continue
    ax_table_names "$disk" || continue
    while read -r num start size type uuid; do
      [[ -n $uuid ]] || continue
      name=$(awk -v u="${uuid^^}" '$1 == u { $1 = ""; sub(/^ /, ""); print; exit }' <<< "$AX_NAMES")
      [[ $name =~ ^demiarch-([0-9a-f]{8})-(esp|root|home|swap|part)$ ]] || continue
      runid=${BASH_REMATCH[1]} role=${BASH_REMATCH[2]}
      found+=("${uuid^^} $disk $(ax_role_mount "$role") $start $size $type")
      run_lines+=("$runid")
      ids+=("${uuid^^}")
      [[ " ${runs[*]} " == *" $runid "* ]] || runs+=("$runid")
      [[ " ${disks[*]} " == *" $disk "* ]] || disks+=("$disk")
    done <<< "$AX_ENTRIES"
  done
  (( ${#found[@]} )) || return 0
  # Ignore completed installs whose final rename failed, so they do not block recovery
  # of another, unfinished run.
  if (( ${#runs[@]} > 1 )); then
    for runid in "${runs[@]}"; do
      subset=()
      for ((i=0; i<${#found[@]}; i++)); do
        [[ ${run_lines[i]} != "$runid" ]] || subset+=("${found[i]}")
      done
      if ax_guard_completed "${subset[@]}"; then
        remaining+=("${subset[@]}")
        remaining_runs+=("$runid")
      fi
    done
    found=("${remaining[@]}")
    runs=("${remaining_runs[@]}")
    if (( ${#found[@]} == 0 )); then
      AX_LEFT_REJECTED=1
      return 0
    fi
    ids=() disks=()
    for name in "${found[@]}"; do
      read -r uuid disk _ <<< "$name"
      ids+=("$uuid")
      [[ " ${disks[*]} " == *" $disk "* ]] || disks+=("$disk")
    done
  fi
  if (( ${#runs[@]} > 1 )); then
    printf 'warning: partitions tagged by %s different unfinished Advanced runs were found (%s); they are not offered as leftovers. Remove them manually if they are not needed.\n' "${#runs[@]}" "${runs[*]}" >&2
    return 0
  fi
  if ! ax_tagged_sanity "${found[@]}"; then
    printf 'warning: ignoring the tagged partitions of an earlier Advanced run: %s. Nothing was touched.\n' "$AX_PROBLEM" >&2
    AX_LEFT_REJECTED=1
    return 0
  fi
  # Every leftover must still be where the table says, checked by PARTUUID.
  for name in "${found[@]}"; do
    read -r uuid disk role start size type <<< "$name"
    if ! ax_find_partuuid "$uuid" || [[ $AX_FOUND_DISK != "$disk" || $AX_FOUND_START != "$start" \
      || $AX_FOUND_SIZE != "$size" || ${AX_FOUND_TYPE^^} != "${type^^}" ]]; then
      printf 'warning: ignoring the tagged partitions of an earlier Advanced run: the partition with PARTUUID %s is missing or changed.\n' "$uuid" >&2
      AX_LEFT_REJECTED=1
      return 0
    fi
  done
  for disk in "${disks[@]}"; do
    ax_table_entries "$disk" || continue
    while read -r num start size type uuid; do
      [[ -n $uuid ]] || continue
      [[ " ${ids[*]} " == *" ${uuid^^} "* ]] && continue
      old+=("old $disk ${uuid^^} $start $((start + size)) $type")
    done <<< "$AX_ENTRIES"
  done
  AX_LEFT=("${found[@]}")
  AX_LEFT_OLD=$(printf '%s\n' "${old[@]}")
  AX_LEFT_STATE=''
  AX_LEFT_TAGS=1
  AX_CHECK_DISKS=("${disks[@]}")
}

# Offer to reuse or remove leftovers. Called after the target tables are read, before planning.
ax_handle_leftovers() {
  local line uuid disk role start size type problem answer
  AX_TMP_LEFT=$(mktemp -d) || adv_die "cannot create a temporary directory"
  ax_find_tagged_leftovers
  if (( ! AX_LEFT_TAGS )); then
    if (( AX_LEFT_REJECTED )); then
      AX_LEFT=() AX_LEFT_STATE='' AX_LEFT_OLD=''
    else
      ax_find_leftovers
    fi
  fi
  rm -rf -- "$AX_TMP_LEFT"
  (( ${#AX_LEFT[@]} )) || return 0

  # Every leftover must still be exactly where it was recorded.
  for line in "${AX_LEFT[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    if ! ax_find_partuuid "$uuid" || [[ $AX_FOUND_START != "$start" || $AX_FOUND_SIZE != "$size" \
      || ${AX_FOUND_TYPE^^} != "${type^^}" ]]; then
      printf 'warning: ignoring the record of an earlier Advanced run: the partition with PARTUUID %s is missing or changed.\n' "$uuid" >&2
      AX_LEFT=()
      return 0
    fi
  done
  if ! ax_guard_completed "${AX_LEFT[@]}"; then
    AX_LEFT=()
    return 0
  fi
  if ! problem=$(ax_check_old "$AX_LEFT_OLD"); then
    adv_die "an earlier Advanced run left partitions, but $problem; nothing was removed"
  fi

  printf '\nAn earlier Advanced install did not finish and left these partitions:\n'
  ax_show_leftovers
  ax_read_line "Type  reuse  to install onto them, or  remove  to delete only these partitions: "
  answer=$AX_ANSWER
  case $answer in
    reuse|remove)
      if ! ax_guard_completed "${AX_LEFT[@]}"; then
        adv_die "the earlier Advanced partitions cannot be reused or removed"
      fi ;;
  esac
  case $answer in
    reuse)
      AX_REUSE=1 ;;
    remove)
      printf '\nThese partitions will be deleted:\n'
      ax_show_leftovers
      ax_read_line "Type  remove leftovers  to confirm deleting only the partitions listed above: "
      [[ $AX_ANSWER == 'remove leftovers' ]] || adv_die "removal was not confirmed, so nothing was done"
      AX_CREATED=("${AX_LEFT[@]}")
      AX_CLEANED=1
      ax_remove_created || adv_die "the leftover partitions could not be removed"
      AX_CLEANED=0
      AX_LEFT=()
      ax_reload_targets ;;
    *) adv_die "neither reuse nor remove was chosen, so nothing was done" ;;
  esac
}

# Plan the verified leftovers as the existing partitions they are, matched by PARTUUID.
# They are reformatted in place: no new partition is planned in their space, no partition
# number is assigned, and nothing is appended for them. Called before each allocation.
ax_bind_reuse() {
  local m line uuid disk role start size type p ss bytes
  local -a want=()
  (( AX_REUSE )) || return 0
  # Only leftovers that passed the completion guard and the identity checks are reused.
  if ! ax_guard_completed "${AX_LEFT[@]}"; then
    adv_die "the earlier Advanced partitions cannot be reused or removed"
  fi
  if (( AX_LEFT_TAGS )) && ! ax_tagged_sanity "${AX_LEFT[@]}"; then
    adv_die "the earlier Advanced partitions cannot be reused: $AX_PROBLEM"
  fi
  for m in "${AD_MOUNTS[@]}"; do
    [[ -n ${AD_REQ["$m.disk"]:-} ]] || continue
    # Separately selected existing partitions keep their own keep/format action.
    [[ -z ${AD_REQ["$m.action"]:-} ]] || continue
    want+=("$m")
    for line in disk start end number part type fs name reuse partuuid; do
      unset "AD_PLAN[$m.$line]"
    done
  done
  for line in "${AX_LEFT[@]}"; do
    read -r uuid disk role start size type <<< "$line"
    uuid=${uuid^^}
    if ! ax_find_partuuid "$uuid" || [[ $AX_FOUND_DISK != "$disk" || $AX_FOUND_START != "$start" \
      || $AX_FOUND_SIZE != "$size" || ${AX_FOUND_TYPE^^} != "${type^^}" ]]; then
      adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
    fi
    p=$AX_FOUND_PART
    [[ " ${want[*]} " == *" $role "* && ${AD_REQ["$role.disk"]} == "$disk" \
       && " ${AD_DISK["$disk.parts"]:-} " == *" $p "* ]] \
      || adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
    ss=${AD_DISK["$disk.ss"]}
    bytes=${AD_REQ["$role.bytes"]}
    if [[ $bytes != rest ]] && { ! adv_is_uint "$bytes" || (( bytes != size * ss )); }; then
      adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
    fi
    if [[ -n ${AD_REQ["$role.start"]:-} && ${AD_REQ["$role.start"]} != "$start" ]]; then
      adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
    fi
    [[ ${AD_DEV["$p.partuuid"]^^} == "$uuid" ]] \
      || adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
    for m in "${AD_MOUNTS[@]}"; do
      if [[ -n ${AD_REQ["$m.action"]:-} && ${AD_REQ["$m.partition"]:-} == "$p" ]]; then
        adv_die "$p is selected more than once ($role and $m)"
      fi
    done
    AD_PLAN["$role.disk"]=$disk
    AD_PLAN["$role.start"]=$start
    AD_PLAN["$role.end"]=$((start + size))
    AD_PLAN["$role.number"]=$AX_FOUND_NUM
    AD_PLAN["$role.part"]=$p
    AD_PLAN["$role.type"]=${type^^}
    AD_PLAN["$role.partuuid"]=$uuid
    AD_PLAN["$role.reuse"]=$uuid
    case $role in
      /boot) AD_PLAN["$role.fs"]=FAT32; AD_PLAN["$role.name"]='demiArch ESP' ;;
      swap) AD_PLAN["$role.fs"]=swap; AD_PLAN["$role.name"]='demiArch swap' ;;
      /) AD_PLAN["$role.fs"]=Btrfs; AD_PLAN["$role.name"]='demiArch root' ;;
      *) AD_PLAN["$role.fs"]=Btrfs; AD_PLAN["$role.name"]='demiArch home' ;;
    esac
  done
  for m in "${want[@]}"; do
    [[ -n ${AD_PLAN["$m.reuse"]:-} ]] \
      || adv_die "this plan does not match the partitions left by the earlier Advanced run; run again and choose remove"
  done
}

# True when the planned mount point reuses a verified leftover partition (by PARTUUID).
ax_is_reused() {
  local m=$1 uuid line
  (( AX_REUSE )) || return 1
  uuid=${AD_PLAN["$m.reuse"]:-}
  [[ -n $uuid && ${AD_PLAN["$m.partuuid"]:-} == "$uuid" ]] || return 1
  for line in "${AX_LEFT[@]}"; do
    [[ ${line%% *} == "$uuid" ]] && return 0
  done
  return 1
}
ax_reload_targets() {
  local dev
  ax_probe_partitions_quiet || adv_die "cannot list block devices"
  adv_scan_signatures
  local key
  for dev in "${AD_TARGETS[@]}"; do
    # Forget entries of the removed partitions before reading the table again.
    for key in "${!AD_TGT[@]}"; do
      [[ $key == "$dev.entry."* ]] && unset "AD_TGT[$key]"
    done
    AD_DISK["$dev.parts"]=''
    adv_read_table "$dev"
  done
}

# Entry after the plan is allocated and the review printed. Runs inside the planner subshell.
adv_execute() {
  local repo=$1 m
  adv_recheck_shared_exec
  AX_TMP=$(mktemp -d) || adv_die "cannot create a temporary directory"
  trap ax_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP

  ax_refuse_bypass
  [[ -z $AD_MNT_BUSY ]] || adv_die "$AD_MNT_BUSY is already mounted; unmount it before installing"
  if ! ax_test_hook; then
    [[ -d /run/archiso ]] || adv_die "this only runs from the Arch ISO. This is an installed system, so nothing was touched."
    [[ $EUID -eq 0 ]] || adv_die "this has to run as root"
    [[ -z ${DEMIARCH_SYSROOT:-} ]] || adv_die "DEMIARCH_SYSROOT is only for dry runs and tests"
  elif [[ -n ${DEMIARCH_SYSROOT:-} ]]; then
    # A mock sysroot may only run with test doubles, never with the system disk tools.
    local tool resolved
    local -a mock_tools=(lsblk blkid sfdisk wipefs mkfs.fat mkfs.btrfs mount umount btrfs udevadm blockdev)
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
  ax_bind_reuse
  for m in "${AD_TARGETS[@]}"; do
    adv_allocate "$m"
  done
  ax_planned > "$AX_TMP/replanned"
  cmp -s "$saved_plan" "$AX_TMP/replanned" || adv_die "the planned layout no longer matches the disks; review them again"
  ax_check_all_selected
  adv_recheck_shared_exec

  : > "$AX_LOG" 2>/dev/null || true
  ax_log "Advanced install confirmed for ${AD_TARGETS[*]}"
  if (( AX_REUSE )); then
    AX_CREATED=("${AX_LEFT[@]}")
    ax_done "reusing the partitions left by the earlier Advanced run"
  else
    ax_append_partitions
  fi
  ax_probe_partitions_only
  ax_verify_new_partitions
  ax_format
  ax_mount
  ax_write_esp_state
  if ax_test_hook && [[ ${DEMIARCH_ADVANCED_CRASH:-} == 1 ]]; then
    # Test hook: simulate a crash or power loss, where no cleanup can run.
    AX_SKIP_CLEANUP=1
    ax_log "simulated crash (test hook)"
    exit 137
  fi

  if ax_test_hook && [[ ${DEMIARCH_ADVANCED_STOP_AFTER:-} == mount ]]; then
    ax_log "stopped after mounting (test hook)"
    echo "Stopped after mounting (test hook)."
    return 0
  fi

  ax_prepare_system_install "$repo"
  install_system_after_mount
  # The system installer normally writes the markers itself before unmounting.
  if (( ! AX_MARKED )); then
    ax_mark_completed
  fi
  # Clear saved state first. Renaming the GPT partitions is always the last step.
  ax_forget_state || true
  ax_clear_tags || true
}
