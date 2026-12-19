#!/usr/bin/env bash
# Display settings: resolution, refresh rate and scale for each monitor (demiArch #27).
# Opened from the dA settings menu (settings.sh). rofi dmenus in the launcher's theme, like
# the power menu.
#
#   display.sh                 the menu
#   display.sh list            the connected monitors, with their current mode and scale
#   display.sh resolutions NAME
#                              the resolutions NAME supports, largest first
#   display.sh rates NAME WxH  the refresh rates NAME supports at that resolution, fastest first
#   display.sh apply NAME MODE SCALE
#                              apply MODE (WIDTHxHEIGHT@RATE, preferred, highrr) and SCALE
#                              (a number, or auto) live, ask to keep it, and save it when kept
#   display.sh reset [NAME]    back to the auto-detected settings of hardware.lua, for NAME or
#                              for every monitor
#
# Changes are applied live with "hyprctl eval 'hl.monitor({ ... })'": Hyprland's Lua config
# refuses "hyprctl keyword". After a change, a "Keep these display settings?" question counts
# down; without Keep (Revert, Escape, or no answer in time, for example when the screen went
# black) the previous settings come back. Kept changes are saved to ~/.config/hypr/display.lua,
# the account's own layer that hyprland.lua loads right after hardware.lua, so they survive
# logins and "demiarch update" / "demiarch converge", which never touch that file.
set -uo pipefail

config=${XDG_CONFIG_HOME:-$HOME/.config}
display_file=$config/hypr/display.lua
runtime=${XDG_RUNTIME_DIR:-/tmp}
here=$(dirname "$(readlink -f "$0")")

# sync_xdpi: Xft.dpi follows the new monitor scale (xdpi.sh, demiArch #110), whenever a scale
# was applied, kept, put back or reset.
sync_xdpi() { [[ -x $here/xdpi.sh ]] && "$here/xdpi.sh" >/dev/null 2>&1; return 0; }
confirm_seconds=${DEMIARCH_DISPLAY_CONFIRM_SECONDS:-15}
scale_steps=(1 1.25 1.5 1.75 2 2.25 2.5 3)

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "$1" "$2" 2>/dev/null; return 0; }
die() { echo "display.sh: $*" >&2; notify "Display settings" "$*"; exit 1; }

if ! command -v hyprctl >/dev/null || ! command -v jq >/dev/null; then
  echo "display.sh: hyprctl and jq are needed" >&2
  exit 1
fi

# One display menu at a time. Only the interactive menu takes the lock, so the helpers
# (list, resolutions, rates) still answer while a menu is open.
if [[ ${1:-menu} == menu ]]; then
  exec 9>"$runtime/demiarch-display.$(id -u).lock"
  flock -n 9 || exit 0
fi

# ───────────────────────────────────────────────────────────────────────────── monitors ──
monitors_json='[]'
load_monitors() {
  monitors_json=$(hyprctl monitors -j 2>/dev/null) || monitors_json=""
  jq -e 'type == "array"' <<< "$monitors_json" >/dev/null 2>&1 || monitors_json='[]'
}

monitor_names() { jq -r '.[] | select(.disabled != true) | .name' <<< "$monitors_json"; }

# monitor_field NAME FIELD: one field of a monitor, as text.
monitor_field() {
  jq -r --arg n "$1" --arg f "$2" '.[] | select(.name == $n) | .[$f] // empty' <<< "$monitors_json"
}

fmt_rate() { LC_ALL=C awk -v r="$1" 'BEGIN { printf "%.2f", r + 0 }'; }
trim_number() { LC_ALL=C awk -v n="$1" 'BEGIN { printf "%g", n + 0 }'; }

# current_mode NAME: "WIDTHxHEIGHT@RATE" of the monitor as it is now.
current_mode() {
  local w h r
  w=$(monitor_field "$1" width); h=$(monitor_field "$1" height); r=$(monitor_field "$1" refreshRate)
  printf '%sx%s@%s' "$w" "$h" "$(fmt_rate "$r")"
}

current_scale() { trim_number "$(monitor_field "$1" scale)"; }

# monitor_modes NAME: every available mode as "WIDTHxHEIGHT RATE". Hyprland lists them as
# "3840x2160@120.00Hz"; interlaced modes are left out.
monitor_modes() {
  jq -r --arg n "$1" '.[] | select(.name == $n) | .availableModes[]?' <<< "$monitors_json" \
    | sed -n 's/^\([0-9]\+x[0-9]\+\)@\([0-9.]\+\)Hz\{0,1\}$/\1 \2/p'
}

resolutions() {
  monitor_modes "$1" | awk '{ split($1, d, "x"); print d[1] * d[2], $1 }' \
    | sort -k1,1nr -k2,2r | awk '!seen[$2]++ { print $2 }'
}

rates() {
  monitor_modes "$1" | awk -v res="$2" '$1 == res { printf "%.2f\n", $2 }' | sort -gr | awk '!seen[$0]++'
}

# ────────────────────────────────────────────────────────────────────────── live apply ──
valid_name() { [[ $1 =~ ^[A-Za-z0-9._-]+$ ]]; }
valid_mode() {
  [[ $1 =~ ^([0-9]+x[0-9]+(@[0-9]+(\.[0-9]+)?)?|preferred|highrr|highres|maxwidth)$ ]]
}
valid_scale() {
  [[ $1 == auto ]] && return 0
  [[ $1 =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  LC_ALL=C awk -v s="$1" 'BEGIN { exit !(s >= 0.25 && s <= 4) }'
}

# lua_eval CODE: run Lua in Hyprland. Fails unless Hyprland answers "ok".
lua_eval() {
  local out
  out=$(hyprctl eval "$1" 2>&1) || { echo "display.sh: hyprctl eval failed: $out" >&2; return 1; }
  [[ $out == ok* ]] || { echo "display.sh: Hyprland refused the change: $out" >&2; return 1; }
}

# monitor_lua NAME MODE SCALE: the hl.monitor call. Position and rotation stay as they are.
monitor_lua() {
  local scale=$3 pos transform
  [[ $scale == auto ]] || scale=$(trim_number "$scale")
  [[ $scale == auto ]] && scale='"auto"'
  pos="$(monitor_field "$1" x)x$(monitor_field "$1" y)"
  [[ $pos =~ ^-?[0-9]+x-?[0-9]+$ ]] || pos=auto
  transform=$(monitor_field "$1" transform)
  [[ $transform =~ ^[0-7]$ ]] || transform=0
  printf 'hl.monitor({ output = "%s", mode = "%s", position = "%s", scale = %s, transform = %s })' \
    "$1" "$2" "$pos" "$scale" "$transform"
}

apply_live() { lua_eval "$(monitor_lua "$1" "$2" "$3")"; }
restore_live() { hyprctl eval "$(monitor_lua "$1" "$2" "$3")" >/dev/null 2>&1 || true; }

# ───────────────────────────────────────────────────────────────────────── display.lua ──
# The file holds one block per monitor:
#   -- display: NAME
#   hl.monitor({ ... })
#   -- end: NAME

saved_for() {
  [[ -f $display_file ]] || return 0
  sed -n "/^-- display: $1\$/,/^-- end: $1\$/p" "$display_file" \
    | sed -n 's/.*mode = "\([^"]*\)".*scale = \([^,]*\).*/\1 \2/p' | head -n 1
}

# write_entry NAME MODE SCALE: save (or replace) the monitor's block.
write_entry() {
  local tmp
  mkdir -p "$(dirname "$display_file")"
  tmp=$(mktemp "$display_file.XXXXXX") || return 1
  {
    echo "-- Display settings chosen in demiArch (dA > Display settings). Loaded right after"
    echo "-- hardware.lua, so these win over the auto-detected settings. Delete this file, or use"
    echo "-- Reset to auto-detected in Display settings, to go back to hardware.lua."
    if [[ -f $display_file ]]; then
      awk -v n="$1" '
        $0 == "-- display: " n { skip = 1 }
        skip && $0 == "-- end: " n { skip = 0; next }
        skip { next }
        /^-- Display settings chosen/ { next }
        /^-- hardware[.]lua, so these/ { next }
        /^-- Reset to auto-detected in Display/ { next }
        { print }' "$display_file"
    fi
    printf -- '-- display: %s\n%s\n-- end: %s\n' "$1" "$(monitor_lua "$1" "$2" "$3")" "$1"
  } > "$tmp"
  mv "$tmp" "$display_file"
}

# drop_entry NAME|"": forget the saved settings of one monitor, or of all of them.
drop_entry() {
  local tmp
  [[ -f $display_file ]] || return 0
  if [[ -z $1 ]]; then rm -f "$display_file"; return 0; fi
  tmp=$(mktemp "$display_file.XXXXXX") || return 1
  awk -v n="$1" '
    $0 == "-- display: " n { skip = 1 }
    skip && $0 == "-- end: " n { skip = 0; next }
    skip { next }
    { print }' "$display_file" > "$tmp"
  if grep -q '^-- display: ' "$tmp"; then mv "$tmp" "$display_file"; else rm -f "$tmp" "$display_file"; fi
}

# ───────────────────────────────────────────────────────────────────────────── confirm ──
snapshot_file=""
snapshot() {
  snapshot_file=$(mktemp "$runtime/demiarch-display.XXXXXX")
  if [[ -f $display_file ]]; then cp "$display_file" "$snapshot_file"; else echo absent > "$snapshot_file"; fi
}
restore_snapshot() {
  if [[ $(cat "$snapshot_file" 2>/dev/null) == absent ]]; then rm -f "$display_file"
  else cp "$snapshot_file" "$display_file"; fi
  rm -f "$snapshot_file"
}

# A change waiting for the Keep/Revert answer: "change NAME OLD_MODE OLD_SCALE", or "reset"
# followed by the monitors' old settings, one "NAME MODE SCALE" per line. Empty when nothing
# waits. While it is set, being stopped (SIGTERM, SIGINT, SIGHUP, or any exit) puts the previous
# settings back, the same as Revert.
pending_file=""
confirm_pid=""
confirm_out=""

# revert_reset: undo a reset (see reset_settings).
revert_reset() {
  local n mode scale saved
  restore_snapshot
  hyprctl reload >/dev/null 2>&1 || true
  # Saved choices are back after the reload; a monitor without one goes back to how it looked.
  while read -r n mode scale; do
    [[ -n $n ]] || continue
    saved=$(saved_for "$n")
    [[ -n $saved ]] && continue
    load_monitors
    restore_live "$n" "$mode" "$scale"
  done < <(tail -n +2 "$pending_file")
}

# kill_confirm: close the countdown question: its timeout, rofi and anything rofi started.
# The question runs in its own session (setsid), so its process group can be signalled
# without touching display.sh or anything else.
kill_confirm() {
  local i
  [[ -n $confirm_pid ]] || return 0
  kill -TERM -- "-$confirm_pid" 2>/dev/null || kill -TERM "$confirm_pid" 2>/dev/null || true
  for (( i = 0; i < 20; i++ )); do
    kill -0 -- "-$confirm_pid" 2>/dev/null || break
    sleep 0.05
  done
  kill -KILL -- "-$confirm_pid" 2>/dev/null || true
  wait "$confirm_pid" 2>/dev/null || true
  confirm_pid=""
}

cleanup_pending() {
  local kind name mode scale
  [[ -n $pending_file && -f $pending_file ]] || return 0
  kill_confirm
  read -r kind name mode scale < "$pending_file" || true
  case $kind in
    change) restore_live "$name" "$mode" "$scale"; restore_snapshot ;;
    reset) revert_reset ;;
  esac
  sync_xdpi
  rm -f "$pending_file" "$snapshot_file" "$confirm_out"
  pending_file=""
}

# end_pending: the answer is in (Keep, Revert, Escape or timeout); the caller settles it.
end_pending() {
  trap - EXIT
  trap - TERM INT HUP
  rm -f "$pending_file"
  pending_file=""
}

stopped() {
  trap - EXIT
  trap - TERM INT HUP
  cleanup_pending
  exit $(( 128 + $1 ))
}

# begin_pending KIND ...: arm the cleanup before the change goes live.
begin_pending() {
  pending_file=$(mktemp "$runtime/demiarch-display.pending.XXXXXX") || die "cannot write to $runtime"
  if [[ $1 == change ]]; then printf '%s\n' "$*" > "$pending_file"
  else printf '%s\n' "$@" > "$pending_file"; fi
  trap 'cleanup_pending' EXIT
  trap 'stopped 15' TERM
  trap 'stopped 2' INT
  trap 'stopped 1' HUP
}

# ask_keep TEXT: true when the user picks Keep before the countdown ends. The question runs in
# the background and is waited for, so a signal that stops display.sh is handled right away
# instead of after the countdown.
ask_keep() {
  local choice status=0
  confirm_out=$(mktemp "$runtime/demiarch-display.answer.XXXXXX") || return 1
  printf '%s\n' "Keep" "Revert" \
    | setsid timeout "$confirm_seconds" rofi -dmenu -p "$1 Reverts in ${confirm_seconds}s" -no-custom -i \
        -selected-row 1 -theme-str "$(menu_theme 2 520)" > "$confirm_out" 2>/dev/null &
  confirm_pid=$!
  wait "$confirm_pid" || status=$?
  confirm_pid=""
  choice=$(cat "$confirm_out" 2>/dev/null)
  rm -f "$confirm_out"
  confirm_out=""
  (( status == 0 )) && [[ $choice == Keep ]]
}

# ──────────────────────────────────────────────────────────────────────────────── menus ──
# menu_theme ROWS [WIDTH]: the power menu's look, sized to the rows.
menu_theme() {
  local rows=$1 width=${2:-380}
  printf 'window { width: %spx; height: 0px; } listview { lines: %s; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: ""; }' \
    "$width" "$rows"
}

# menu PROMPT ROWS [-custom] [WIDTH]: a rofi dmenu; prints the choice, fails when cancelled.
menu() {
  local prompt=$1 rows=$2 custom=-no-custom
  [[ ${3:-} == -custom ]] && custom=""
  (( rows > 10 )) && rows=10
  (( rows < 1 )) && rows=1
  rofi -dmenu -p "$prompt" $custom -i -theme-str "$(menu_theme "$rows" "${4:-380}")"
}

pick_monitor() {
  local count choice n
  local -a names=() lines=()
  mapfile -t names < <(monitor_names)
  count=${#names[@]}
  (( count > 0 )) || die "Hyprland reports no monitors"
  if (( count == 1 )); then echo "${names[0]}"; return 0; fi
  for n in "${names[@]}"; do
    lines+=("$n  $(current_mode "$n" | sed 's/@/ @ /')  scale $(current_scale "$n")")
  done
  choice=$(printf '%s\n' "${lines[@]}" | menu "Monitor" "$count" "" 520) || return 1
  echo "${choice%% *}"
}

# ────────────────────────────────────────────────────────────────────────────── actions ──
# change NAME MODE SCALE: apply live, ask to keep, save when kept, otherwise put it back.
change() {
  local name=$1 mode=$2 scale=$3 old_mode old_scale
  valid_name "$name" || die "not a monitor name: $name"
  valid_mode "$mode" || die "not a mode: $mode"
  valid_scale "$scale" || die "not a scale between 0.25 and 4: $scale"
  [[ -n $(monitor_field "$name" width) ]] || die "no monitor called $name"
  old_mode=$(current_mode "$name"); old_scale=$(current_scale "$name")
  snapshot
  begin_pending change "$name" "$old_mode" "$old_scale"
  if ! apply_live "$name" "$mode" "$scale"; then
    end_pending
    restore_live "$name" "$old_mode" "$old_scale"
    sync_xdpi
    rm -f "$snapshot_file"
    notify "Display settings" "Hyprland did not accept $mode, scale $scale on $name"
    return 1
  fi
  sync_xdpi
  if ask_keep "Keep $mode, scale $scale on $name?"; then
    end_pending
    write_entry "$name" "$mode" "$scale"
    rm -f "$snapshot_file"
    notify "Display settings" "$name: $mode, scale $scale saved"
    return 0
  fi
  end_pending
  restore_live "$name" "$old_mode" "$old_scale"
  restore_snapshot
  sync_xdpi
  return 0
}

# reset_settings NAME|"": drop saved settings and reload, so hardware.lua decides again.
reset_settings() {
  local name=${1:-} n
  [[ -z $name ]] || valid_name "$name" || die "not a monitor name: $name"
  local -a old_names=() old_modes=() old_scales=()
  while read -r n; do
    [[ -n $name && $n != "$name" ]] && continue
    old_names+=("$n"); old_modes+=("$(current_mode "$n")"); old_scales+=("$(current_scale "$n")")
  done < <(monitor_names)
  snapshot
  local -a old_lines=(reset)
  for i in "${!old_names[@]}"; do
    old_lines+=("${old_names[$i]} ${old_modes[$i]} ${old_scales[$i]}")
  done
  begin_pending "${old_lines[@]}"
  drop_entry "$name"
  hyprctl reload >/dev/null 2>&1 || true
  sync_xdpi
  if ask_keep "Keep the auto-detected display settings?"; then
    end_pending
    rm -f "$snapshot_file"
    notify "Display settings" "Back to the auto-detected display settings"
    return 0
  fi
  revert_reset
  sync_xdpi
  end_pending
  return 0
}

interactive() {
  local name choice res rate scale current_res saved mode_now
  local -a list=() items=()
  command -v rofi >/dev/null || die "rofi is not installed"
  "$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)
  [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] || die "not running inside Hyprland"
  load_monitors
  name=$(pick_monitor) || exit 0
  while :; do
    load_monitors
    mode_now=$(current_mode "$name")
    current_res=${mode_now%@*}
    saved=$(saved_for "$name")
    items=(
      "Resolution      ${current_res/x/ × }"
      "Refresh rate    ${mode_now#*@} Hz"
      "Scale           $(current_scale "$name")"
      "Reset to auto-detected"
      "Back"
    )
    [[ -n $saved ]] && items[3]="Reset to auto-detected  (saved: ${saved% *} scale ${saved#* })"
    choice=$(printf '%s\n' "${items[@]}" | menu "Display: $name" "${#items[@]}" "" 460) || exit 0
    case $choice in
      Resolution*)
        mapfile -t list < <(resolutions "$name")
        (( ${#list[@]} )) || list=("$current_res")
        res=$(printf '%s\n' "${list[@]}" | sed 's/x/ × /' | menu "Resolution" "${#list[@]}") || continue
        res=${res// /}; res=${res/×/x}
        # Keep the current refresh rate when the new resolution has it, else use the fastest.
        mapfile -t list < <(rates "$name" "$res")
        rate=${mode_now#*@}
        if (( ${#list[@]} )); then
          [[ " ${list[*]} " == *" $rate "* ]] || rate=${list[0]}
          change "$name" "$res@$rate" "$(current_scale "$name")"
        else
          change "$name" "$res" "$(current_scale "$name")"
        fi
        ;;
      "Refresh rate"*)
        mapfile -t list < <(rates "$name" "$current_res")
        (( ${#list[@]} )) || { notify "Display settings" "No refresh rates listed for $name"; continue; }
        rate=$(printf '%s\n' "${list[@]}" | sed 's/$/ Hz/' | menu "Refresh rate" "${#list[@]}") || continue
        change "$name" "$current_res@${rate% Hz}" "$(current_scale "$name")"
        ;;
      Scale*)
        scale=$( { printf '%s\n' "${scale_steps[@]}"; echo auto; } | menu "Scale (or type one)" 9 -custom) \
          || continue
        scale=${scale// /}
        [[ -n $scale ]] || continue
        valid_scale "$scale" || { notify "Display settings" "Not a scale between 0.25 and 4: $scale"; continue; }
        change "$name" "$mode_now" "$scale"
        ;;
      "Reset to auto-detected"*) reset_settings "$name" ;;
      *) exit 0 ;;
    esac
  done
}

case ${1:-menu} in
  menu) interactive ;;
  list)
    load_monitors
    while read -r n; do printf '%s %s %s\n' "$n" "$(current_mode "$n")" "$(current_scale "$n")"; done \
      < <(monitor_names)
    ;;
  resolutions) load_monitors; resolutions "${2:?monitor}" ;;
  rates) load_monitors; rates "${2:?monitor}" "${3:?WxH}" ;;
  apply) load_monitors; change "${2:?monitor}" "${3:?mode}" "${4:?scale}" ;;
  reset) load_monitors; reset_settings "${2:-}" ;;
  *)
    echo "Usage: ${0##*/} [list | resolutions NAME | rates NAME WxH | apply NAME MODE SCALE | reset [NAME]]" >&2
    exit 1
    ;;
esac
