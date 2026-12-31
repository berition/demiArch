# shellcheck shell=bash
# Preview-only interactive Advanced disk layout (#562). Every complete choice is
# validated and reviewed by the same --plan path as a saved plan.

aui_cleanup() {
  if (( ${WIZ_ACTIVE:-0} )); then wiz_leave; fi
  if [[ -n ${AUI_TMP:-} ]]; then rm -rf -- "$AUI_TMP"; fi
  return 0
}

aui_exit() {
  if (( ${WIZ_ACTIVE:-0} )); then wiz_leave; fi
  echo "Exit (preview only, nothing was written)"
  exit 0
}

aui_human() {
  local b=$1
  if adv_is_uint "$b"; then
    printf '%d.%d GiB' "$((b / 1073741824))" "$(( (b % 1073741824) * 10 / 1073741824 ))"
  else
    printf 'unknown size'
  fi
}

aui_error() {
  if (( AUI_GUIDED )); then
    wiz_message Drive "Check this choice" "$1" "Try again" || true
  else
    printf '%s\n' "$1"
  fi
}

# Show every line, paging through the existing wizard panels in guided mode.
aui_show() {
  local title=$1 text=$2 i=0 j avail
  local -a lines=()
  if (( ! AUI_GUIDED )); then
    printf '\n%s\n%s\n' "$title" "$text"
    return 0
  fi
  wiz_measure
  mapfile -t lines < <(printf '%s\n' "$text" | fold -s -w "$WIZ_INNER_W")
  wiz_page_start Drive "$title" ""
  _wiz_layout "Enter Next page • PgUp Previous • Esc Back"
  avail=$((WIZ_CONTENT_H - WIZ_LINES))
  (( avail > 0 )) || avail=1
  while true; do
    wiz_page_start Drive "$title" ""
    for ((j=i; j<i+avail && j<${#lines[@]}; j++)); do
      wiz_plain_row "${lines[j]}"
    done
    wiz_page_end "Enter Next page • PgUp Previous • Esc Back"
    wiz_key
    case $WIZ_KEY in
      ENTER|RIGHT|PGDN|DOWN|SPACE)
        if (( i + avail >= ${#lines[@]} )); then return 0; fi
        i=$((i + avail)) ;;
      PGUP|UP)
        i=$((i - avail)); (( i >= 0 )) || i=0 ;;
      ESC|LEFT) return 1 ;;
    esac
  done
}

aui_read() {
  if ! IFS= read -r AUI_INPUT; then
    printf '\nerror: input ended. Nothing on your drives was changed.\n' >&2
    exit 1
  fi
  AUI_INPUT=${AUI_INPUT#"${AUI_INPUT%%[![:space:]]*}"}
  AUI_INPUT=${AUI_INPUT%"${AUI_INPUT##*[![:space:]]}"}
  [[ $AUI_INPUT != quit ]] || aui_exit
  return 0
}

# aui_menu TITLE BODY DEFAULT ITEM... ; DEFAULT is a zero-based index.
aui_menu() {
  local title=$1 body=$2 default=$3 item i
  shift 3
  if (( AUI_GUIDED )); then
    local -a items=()
    for item in "$@"; do items+=("${item//|//}"); done
    wiz_menu Drive "$title" "$body" "$default" "${items[@]}" || return 1
    AUI_VALUE=$WIZ_CHOICE
    return 0
  fi
  printf '\n%s\n' "$title"
  [[ -z $body ]] || printf '%s\n' "$body"
  i=1
  for item in "$@"; do
    printf '  %d) %s\n' "$i" "$item"
    i=$((i + 1))
  done
  while true; do
    printf 'Choose [%d] (back, quit): ' "$((default + 1))"
    aui_read
    [[ $AUI_INPUT != back ]] || return 1
    [[ -n $AUI_INPUT ]] || AUI_INPUT=$((default + 1))
    if [[ $AUI_INPUT =~ ^[1-9][0-9]{0,5}$ ]] && (( AUI_INPUT <= $# )); then
      AUI_VALUE=$((AUI_INPUT - 1))
      return 0
    fi
    echo "Choose one of the listed numbers."
  done
}

aui_input() {
  local title=$1 body=$2 default=$3
  if (( AUI_GUIDED )); then
    wiz_input Drive "$title" "$body" "Size" "$default" 0 '' || return 1
    AUI_VALUE=$WIZ_VALUE
    return 0
  fi
  printf '\n%s\n%s\n' "$title" "$body"
  printf 'Size [%s] (back, quit): ' "$default"
  aui_read
  [[ $AUI_INPUT != back ]] || return 1
  AUI_VALUE=${AUI_INPUT:-$default}
}

aui_region_label() {
  local r=$1
  printf '%s — %s free, sectors %s-%s' "${AUI_DISK[r]}" \
    "$(aui_human "$(( (AUI_END[r] - AUI_START[r]) * AUI_SS[r] ))")" \
    "${AUI_START[r]}" "$((AUI_END[r] - 1))"
}

aui_inventory() {
  local disk dev err model serial usage r start end ss free bytes rc warnings
  local best_size=-1
  AUI_DISKS_TEXT='' AUI_DISK=() AUI_START=() AUI_END=() AUI_SS=() AUI_SLOTS=()
  AUI_BEST=-1
  for disk in "${AD_DISKS[@]}"; do
    model=$(adv_clean "${AD_DEV["$disk.model"]}")
    serial=$(adv_clean "${AD_DEV["$disk.serial"]}")
    usage=${AD_DISK["$disk.busy"]:-}
    if [[ -n $usage ]]; then usage="in use: $(adv_clean "$usage")"; else usage="not in use"; fi
    AUI_DISKS_TEXT+="Disk $disk — ${model:-unknown model}, serial ${serial:-unknown}, $(aui_human "${AD_DEV["$disk.size"]}"), $usage"$'\n'
    for dev in "${AD_DEVICES[@]}"; do
      [[ ${AD_DEV["$dev.owner"]} == "$disk" && $dev != "$disk" ]] || continue
      usage=${AD_DEV["$dev.busy"]:-}
      if [[ -n $usage ]]; then usage="in use: $(adv_clean "$usage")"; else usage="not in use"; fi
      if [[ ${AD_DEV["$dev.type"]} == part ]]; then
        AUI_DISKS_TEXT+="  $dev — not touched, $(aui_human "${AD_DEV["$dev.size"]}"), $(adv_describe_existing "$dev"), $usage"$'\n'
      else
        AUI_DISKS_TEXT+="  $dev — $(aui_human "${AD_DEV["$dev.size"]}"), $(adv_describe "$dev"), $usage"$'\n'
      fi
    done

    rc=0
    (
      adv_check_target "$disk"
      adv_read_table "$disk"
      adv_free_regions "$disk" initial
      local n slots=0 a b
      for ((n=1; n<=AD_DISK["$disk.entries"]; n++)); do
        [[ -n ${AD_TGT["$disk.entry.$n"]:-} ]] || slots=$((slots + 1))
      done
      for ((n=0; n<${#AD_FREE_START[@]}; n++)); do
        adv_align_up "${AD_FREE_START[n]}" "${AD_DISK["$disk.align"]}"; a=$AD_N
        adv_align_down "${AD_FREE_END[n]}" "${AD_DISK["$disk.align"]}"; b=$AD_N
        (( b - a >= 1073741824 / AD_DISK["$disk.ss"] )) || continue
        printf '%s %s %s %s\n' "$a" "$b" "${AD_DISK["$disk.ss"]}" "$slots"
      done
    ) > "$AUI_TMP/regions" 2> "$AUI_TMP/error" || rc=$?
    if (( rc != 0 )); then
      err=$(< "$AUI_TMP/error")
      err=${err%. Nothing on your drives was changed.}
      err=${err#error: }
      AUI_DISKS_TEXT+="  Unavailable: $err"$'\n'
      continue
    fi
    while read -r start end ss free; do
      r=${#AUI_DISK[@]}
      AUI_DISK+=("$disk"); AUI_START+=("$start"); AUI_END+=("$end")
      AUI_SS+=("$ss"); AUI_SLOTS+=("$free")
      AUI_DISKS_TEXT+="  Free space: $(aui_region_label "$r")"$'\n'
      bytes=$(( (end - start) * ss ))
      if (( bytes >= AUI_ROOT_NEEDED && free >= 2 && bytes > best_size )); then
        best_size=$bytes
        AUI_BEST=$r
      fi
    done < "$AUI_TMP/regions"
  done
  [[ -n $AUI_DISKS_TEXT ]] || AUI_DISKS_TEXT="No disks detected."$'\n'
  warnings=$(adv_warnings)
  AUI_DISKS_TEXT+=$'\n'"$warnings"
}

aui_pick_region() {
  local m=$1 r default=0 selected=${AUI_REGION[$1]:-} title body item
  local -a items=() indexes=()
  for ((r=0; r<${#AUI_DISK[@]}; r++)); do
    if (( AUI_SLOTS[r] == 0 )); then continue; fi
    if [[ $m == / ]]; then
      (( (AUI_END[r] - AUI_START[r]) * AUI_SS[r] >= AUI_ROOT_NEEDED && AUI_SLOTS[r] >= 2 )) || continue
    fi
    item=$(aui_region_label "$r")
    if [[ $m == / && $AUI_MODE == alongside && $r == "$AUI_BEST" ]]; then
      item+=" (suggested)"
      default=${#items[@]}
    fi
    items+=("$item"); indexes+=("$r")
  done
  if [[ -n $selected ]]; then
    for ((r=0; r<${#indexes[@]}; r++)); do
      if [[ ${indexes[r]} == "$selected" ]]; then default=$r; fi
    done
  fi
  title="Free space for $m"
  body="Only unallocated space will be used. Existing partitions stay untouched."
  if [[ $m == / ]]; then
    body+=" A new 1 GiB EFI system partition will be created in the same region."
  fi
  if [[ $AUI_MODE == alongside ]]; then
    body+=" This region will also hold any /home and swap partitions you add."
  else
    items+=("Use an existing partition (unavailable; coming later)")
  fi
  if (( ${#items[@]} == 0 )); then
    aui_error "No free space is available for $m."
    return 1
  fi
  while true; do
    aui_menu "$title" "$body" "$default" "${items[@]}" || return 1
    if (( AUI_VALUE < ${#indexes[@]} )); then
      AUI_REGION["$m"]=${indexes[AUI_VALUE]}
      return 0
    fi
    aui_error "Selecting existing partitions is unavailable; it is coming later. Choose a free-space region."
    default=0
  done
}

aui_ask_size() {
  local m=$1 title body default value bytes
  case $m in
    /) title="Root (/) size"; default=rest
       body="Root must be at least 20000000000 bytes (20GiB is enough)." ;;
    /home) title="Separate /home size"; default=skip
       body="Optional, at least 1GiB. Enter skip to keep /home inside root." ;;
    swap) title="Swap partition size"; default=skip
       body="Optional, at least 1GiB. Enter skip to use only zram." ;;
    *) return 1 ;;
  esac
  body+=" Use a whole number with GiB or MiB, such as 40GiB, or rest for the remaining space."
  default=${AUI_SIZE["$m"]:-$default}
  while true; do
    aui_input "$title" "$body" "$default" || return 1
    value=${AUI_VALUE#"${AUI_VALUE%%[![:space:]]*}"}
    value=${value%"${value##*[![:space:]]}"}
    if [[ $m != / && $value == skip ]]; then
      AUI_SIZE["$m"]=skip
      return 0
    fi
    if [[ $value == rest ]]; then
      AUI_SIZE["$m"]=rest
      return 0
    fi
    if [[ $value =~ ^([1-9][0-9]{0,8})(MiB|GiB)$ ]]; then
      bytes=${BASH_REMATCH[1]}
      if [[ ${BASH_REMATCH[2]} == GiB ]]; then bytes=$((bytes * 1073741824))
      else bytes=$((bytes * 1048576)); fi
      adv_minimum "$m"
      if (( bytes >= AD_MIN )); then
        AUI_SIZE["$m"]=$value
        return 0
      fi
    fi
    aui_error "Invalid size for $m. $body"
  done
}

# Build the same plan data accepted by --plan, keeping every partition inside
# the free region chosen for it. Fixed sizes precede rest in each region.
aui_build_plan() {
  local m r pass size start bytes ss root=${AUI_REGION[/]}
  local -A cursor=()
  for ((r=0; r<${#AUI_DISK[@]}; r++)); do cursor[$r]=${AUI_START[r]}; done
  ss=${AUI_SS[root]}
  start=${cursor[$root]}
  printf '/boot %s 1GiB start=%s\n' "${AUI_DISK[root]}" "$start" > "$AUI_TMP/plan"
  cursor[$root]=$((start + 1073741824 / ss))
  for pass in fixed rest; do
    for m in / /home swap; do
      size=${AUI_SIZE["$m"]}
      [[ $size != skip ]] || continue
      if [[ $pass == fixed && $size == rest ]]; then continue; fi
      if [[ $pass == rest && $size != rest ]]; then continue; fi
      if [[ $m == / || $AUI_MODE == alongside ]]; then r=$root
      else r=${AUI_REGION["$m"]}; fi
      ss=${AUI_SS[r]}
      start=${cursor[$r]}
      if [[ $size == rest ]]; then
        bytes=$(( (AUI_END[r] - start) * ss ))
      elif [[ $size == *GiB ]]; then
        bytes=$(( ${size%GiB} * 1073741824 ))
      else
        bytes=$(( ${size%MiB} * 1048576 ))
      fi
      if (( start >= AUI_END[r] || start + bytes / ss > AUI_END[r] )); then
        printf 'error: %s does not fit in the selected free space on %s. Choose smaller sizes or another free region.\n' \
          "$m" "${AUI_DISK[r]}" > "$AUI_TMP/error"
        return 1
      fi
      printf '%s %s %s start=%s\n' "$m" "${AUI_DISK[r]}" "$size" "$start" >> "$AUI_TMP/plan"
      cursor[$r]=$((start + bytes / ss))
    done
  done
}

aui_skipped() {
  local m
  case $1 in
    home-region) m=/home ;;
    swap-region) m=swap ;;
    *) return 1 ;;
  esac
  if [[ $AUI_MODE == alongside || ${AUI_SIZE["$m"]:-skip} == skip ]]; then return 0; fi
  return 1
}

adv_ui_main() {
  local plain=$1 dry=${2-1} lib
  AUI_DRY=$dry
  local overview_title="Advanced disk layout (preview only)" layout_note="This is a preview. Nothing will be written to your disks."
  if [[ -z $dry ]]; then
    overview_title="Advanced disk layout"
    layout_note="Nothing has been written yet. You will be asked to confirm before any disk changes."
  fi
  AUI_PLAN_FILE=''
  lib=${BASH_SOURCE[0]%/*}
  local -a steps=(overview mode root-region root-size home-size home-region swap-size swap-region review)
  local step=0 rc direction default valid

  AUI_GUIDED=0 AUI_TMP='' AUI_MODE=alongside
  declare -gA AUI_REGION=() AUI_SIZE=()
  AUI_TMP=$(mktemp -d) || adv_die "cannot create a temporary directory"
  trap aui_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM HUP

  if [[ -z $plain && -r $lib/wizard.sh ]]; then
    # shellcheck source=core/lib/wizard.sh
    source "$lib/wizard.sh"
    if wiz_available; then
      AUI_GUIDED=1
      WIZ_STEPS=(Disks Layout Review)
      wiz_init
    fi
  fi

  adv_align_up 20000000000 1048576
  AUI_ROOT_NEEDED=$((AD_N + 1073741824))
  aui_inventory

  while true; do
    rc=0
    case ${steps[step]} in
      overview)
        aui_show "$overview_title" "$AUI_DISKS_TEXT" || aui_exit ;;
      mode)
        default=0
        [[ $AUI_MODE != manual ]] || default=1
        aui_menu "How should demiArch use the free space?" \
          "$layout_note" "$default" \
          "Install alongside using free space" "Choose partitions manually" || rc=1
        if (( rc == 0 )); then
          if (( AUI_VALUE == 0 )); then AUI_MODE=alongside; else AUI_MODE=manual; fi
        fi ;;
      root-region) aui_pick_region / || rc=1 ;;
      root-size) aui_ask_size / || rc=1 ;;
      home-size) aui_ask_size /home || rc=1 ;;
      home-region) aui_pick_region /home || rc=1 ;;
      swap-size) aui_ask_size swap || rc=1 ;;
      swap-region) aui_pick_region swap || rc=1 ;;
      review)
        valid=0
        : > "$AUI_TMP/error"
        if aui_build_plan; then
          bash "$lib/../install.sh" --advanced --dry-run --plan "$AUI_TMP/plan" \
            > "$AUI_TMP/review" 2> "$AUI_TMP/error" || valid=1
          if (( ! valid )) && [[ -z $AUI_DRY ]] && grep -q '^This plan cannot be installed by the current version:' "$AUI_TMP/review"; then
            sed -n '/^This plan cannot be installed by the current version:/,/^$/p' "$AUI_TMP/review" > "$AUI_TMP/error"
            valid=1
          fi
        else
          valid=1
        fi
        if (( valid )); then
          aui_show "This layout cannot be used" "$(< "$AUI_TMP/error")" || true
        elif aui_show "Review the disk plan" "$(< "$AUI_TMP/review")"; then
          if [[ -n $AUI_DRY ]]; then
            aui_menu "Review the disk plan" "This is a preview. Nothing will be written to your disks." 0 \
              "Exit (preview only, nothing was written)" "Back to editing" || AUI_VALUE=1
            if (( AUI_VALUE == 0 )); then aui_exit; fi
          else
            aui_menu "Review the disk plan" "Nothing has been written yet." 1 \
              "Continue to confirmation" "Back to editing" || AUI_VALUE=1
            if (( AUI_VALUE == 0 )); then
              AUI_PLAN_FILE=$(mktemp) || adv_die "cannot create a temporary plan file"
              cp "$AUI_TMP/plan" "$AUI_PLAN_FILE"
              if (( ${WIZ_ACTIVE:-0} )); then wiz_leave; fi
              trap 'rm -f -- "$AUI_PLAN_FILE"; aui_cleanup' EXIT
              return 0
            fi
          fi
        fi
        step=2
        rc=1 ;;
    esac

    if (( rc != 0 )); then direction=-1; else direction=1; fi
    step=$((step + direction))
    if (( step < 0 )); then aui_exit; fi
    while aui_skipped "${steps[step]}"; do step=$((step + direction)); done
  done
}
