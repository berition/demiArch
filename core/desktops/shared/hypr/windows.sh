#!/usr/bin/env bash
# Windows settings (#274): per-mode window behavior, opened from the dA Settings Hub
# (settings.sh) and the main launcher. A native GTK3 + gtk-layer-shell menu (demiarch_menu.py), like Update
# channel, that replaced the standalone Title bars entry. It lists two settings with their
# current choice; picking one opens its four choices, and Escape there goes back to this page.
#
#   windows.sh [--anchor CORNER]    the Windows page, centred, or in CORNER with --anchor (#167)
#   windows.sh status              both settings, the desktop mode, and the follow_mouse it gets
#   windows.sh get [SETTING]       one setting (title-bars or focus-on-hover), or both
#   windows.sh set SETTING VALUE [--dry-run]
#                                  save VALUE for SETTING and reload Hyprland; --dry-run only
#                                  prints what would change
#   windows.sh title-bars [--anchor CORNER]
#                                  the Title bars choices (same as titlebars.sh)
#   windows.sh focus-on-hover [--anchor CORNER]
#                                  the Focus on hover choices
#
# SETTING is title-bars or focus-on-hover. VALUE is both, tiling, floating, or never.
#   Title bars (hyprbars), saved in ~/.config/demiarch/hyprbars, default floating:
#     the modes that show window title bars.
#   Focus on hover (Hyprland input:follow_mouse), saved in ~/.config/demiarch/focus-on-hover,
#   default tiling: the modes where moving the mouse over a window focuses it (follow_mouse 1).
#     The other mode keeps click-to-focus (follow_mouse 2).
# mode-common.lua reads both files on every start and reload, so a change applies at once and
# a mode switch ("demiarch mode", which reloads Hyprland) applies the choice for the new mode.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
config_dir=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch
state_dir=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "$1" "$2" 2>/dev/null; return 0; }

die() { echo "windows.sh: $*" >&2; exit 1; }

# setting_key NAME: the canonical setting name, or nothing.
setting_key() {
  case ${1:-} in
    title-bars|titlebars|title_bars) printf 'title-bars' ;;
    focus-on-hover|focus|follow-mouse|focus_on_hover) printf 'focus-on-hover' ;;
  esac
}

setting_file() {
  case $1 in
    title-bars) printf '%s/hyprbars' "$config_dir" ;;
    focus-on-hover) printf '%s/focus-on-hover' "$config_dir" ;;
  esac
}

setting_default() {
  case $1 in
    title-bars) printf 'floating' ;;
    focus-on-hover) printf 'tiling' ;;
  esac
}

setting_label() {
  case $1 in
    title-bars) printf 'Title bars' ;;
    focus-on-hover) printf 'Focus on hover' ;;
  esac
}

is_valid() {
  case $1 in
    both|tiling|floating|never) return 0 ;;
    *) return 1 ;;
  esac
}

# current SETTING: the saved choice, or the default when none is saved or it is not valid.
current() {
  local file saved=''
  file=$(setting_file "$1")
  [[ -r $file ]] && saved=$(head -n 1 "$file" | tr -d '[:space:]' || true)
  if is_valid "$saved"; then printf '%s' "$saved"; else setting_default "$1"; fi
}

# current_mode: the saved desktop mode, else the install's starting mode (as "demiarch mode").
current_mode() {
  local saved=''
  [[ -r $state_dir/desktop-mode ]] && saved=$(head -n 1 "$state_dir/desktop-mode" | tr -d '[:space:]' || true)
  case $saved in
    floating|standard) printf 'floating' ;;
    tiling) printf 'tiling' ;;
    *) case $(readlink "${XDG_CONFIG_HOME:-$HOME/.config}/hypr/mode.lua" 2>/dev/null || true) in
         */desktops/tiling/*|*/desktops/native/*) printf 'tiling' ;;
         *) printf 'floating' ;;
       esac ;;
  esac
}

# follow_mouse SETTING MODE: 1 (hover-focus) when SETTING covers MODE, else 2 (click-to-focus).
follow_mouse() {
  if [[ $1 == both || $1 == "$2" ]]; then printf '1'; else printf '2'; fi
}

describe() {
  local setting=$1 value=$2
  if [[ $setting == title-bars ]]; then
    case $value in
      floating) printf 'Floating mode only (default)' ;;
      tiling)   printf 'Tiling mode only' ;;
      both)     printf 'Both Floating and Tiling modes' ;;
      never)    printf 'Never show title bars' ;;
    esac
  else
    case $value in
      tiling)   printf 'Hover-focus in Tiling mode, click-to-focus in Floating mode (default)' ;;
      floating) printf 'Hover-focus in Floating mode, click-to-focus in Tiling mode' ;;
      both)     printf 'Hover-focus in both Floating and Tiling modes' ;;
      never)    printf 'Click-to-focus in both Floating and Tiling modes' ;;
    esac
  fi
}

status() {
  local mode tb fh
  mode=$(current_mode)
  tb=$(current title-bars)
  fh=$(current focus-on-hover)
  printf 'Title bars: %s\n' "$tb"
  printf 'Focus on hover: %s\n' "$fh"
  printf 'Mode: %s\n' "$mode"
  printf 'follow_mouse: %s\n' "$(follow_mouse "$fh" "$mode")"
}

in_hyprland() { [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null; }

# save SETTING VALUE DRY: validate, then write the file and reload Hyprland unless DRY is 1.
save() {
  local setting=$1 value=${2:-} dry=${3:-0} file tmp label
  label=$(setting_label "$setting")
  if ! is_valid "$value"; then
    echo "windows.sh: invalid $label choice '$value' (expected: both, tiling, floating, never)" >&2
    return 1
  fi
  file=$(setting_file "$setting")
  if (( dry )); then
    if [[ $(current "$setting") == "$value" ]]; then
      printf 'dry-run: %s is already %s; nothing would change\n' "$label" "$value"
    else
      printf 'dry-run: would set %s from %s to %s and reload Hyprland\n' "$label" "$(current "$setting")" "$value"
    fi
    return 0
  fi
  mkdir -p "$config_dir" || return 1
  tmp=$(mktemp "$file.XXXXXX") || return 1
  printf '%s\n' "$value" > "$tmp"
  mv -f "$tmp" "$file" || return 1
  if in_hyprland; then
    hyprctl reload >/dev/null 2>&1 || true
  fi
  notify "$label" "$label: $value ($(describe "$setting" "$value"))"
}

# --anchor CORNER / --corner CORNER (#167): open in the corner of the menu that launched us.
menu_py=$here/demiarch_menu.py
run_menu() {
  if [[ -n ${DEMIARCH_MENU_BIN:-} ]]; then
    "$DEMIARCH_MENU_BIN" "$@"
  else
    python3 "$menu_py" "$@"
  fi
}

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/windows-settings.py ]]; then
    exec python3 "$here/windows-settings.py" "$@"
  fi
  die "python3 or windows-settings.py is missing, so the Windows settings window cannot open"
}

menu_anchor=center
anchor_given=0
dry=0
as_json=0
dump_json=0
declare -a args=()
while (( $# )); do
  case $1 in
    --anchor|--corner)
      menu_anchor=${2:-center}; anchor_given=1; shift 2 2>/dev/null || shift $# ;;
    --anchor=*|--corner=*)
      menu_anchor=${1#*=}; anchor_given=1; shift ;;
    --dry-run|dry-run)
      dry=1; shift ;;
    --json)
      as_json=1; shift ;;
    --dump)
      dump_json=1; shift ;;
    *)
      args+=("$1"); shift ;;
  esac
done
set -- "${args[@]}"

usage() {
  echo "usage: windows.sh [settings [--dump] | menu | --anchor CORNER | status | last | get [SETTING] | set SETTING VALUE [--dry-run] | title-bars | focus-on-hover]" >&2
}

# Default invocation opens the full centered GTK3 settings window (#326).
# Explicit non-center --anchor, "menu", "title-bars", "focus-on-hover", or --dry-run keeps the popup menu.
cmd=${1:-}
if [[ -z $cmd ]]; then
  if (( dry )) || { (( anchor_given )) && [[ $menu_anchor != center ]]; }; then
    cmd=menu
  else
    cmd=settings
  fi
fi

if (( dry )) && [[ $cmd != set && $cmd != menu && $cmd != title-bars && $cmd != focus-on-hover ]]; then
  die "--dry-run goes with set SETTING VALUE or menu"
fi

case $cmd in
  settings)
    if (( dump_json )); then
      settings_window --dump
    else
      settings_window
    fi
    exit ;;
  status)
    (( $# == 1 )) || die "status takes no arguments"
    status; exit ;;
  last)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu last "${extra[@]}"; exit $? ;;
  get)
    (( $# <= 2 )) || die "get takes at most one setting"
    if (( $# == 1 )); then
      printf 'title-bars: %s\n' "$(current title-bars)"
      printf 'focus-on-hover: %s\n' "$(current focus-on-hover)"
    else
      key=$(setting_key "$2")
      [[ -n $key ]] || die "unknown setting '$2' (expected: title-bars, focus-on-hover)"
      current "$key"; echo
    fi
    exit ;;
  set)
    key=$(setting_key "${2:-}")
    [[ -n $key ]] || die "unknown setting '${2:-}' (expected: title-bars, focus-on-hover)"
    (( $# == 3 )) || die "set needs a setting and a value"
    save "$key" "$3" "$dry"; exit ;;
  menu|title-bars|focus-on-hover) ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) usage; exit 1 ;;
esac
start=$cmd

# choose SETTING [NO_TOGGLE]: the four choices of one setting, with the current one marked.
# Returns 1 when the menu was closed without a choice (back to the Windows page).
choose() {
  local setting=$1 no_toggle=${2:-0} label now pick badge
  local -a names=(floating tiling both never) rows=() margs=()
  [[ $setting == focus-on-hover ]] && names=(tiling floating both never)
  label=$(setting_label "$setting")
  now=$(current "$setting")
  for name in "${names[@]}"; do
    badge=""
    [[ $name == "$now" ]] && badge="current"
    rows+=("$name"$'\t'"$name"$'\t'"$(describe "$setting" "$name")"$'\t'"preferences-system-windows"$'\t'""$'\t'"$badge")
  done
  margs=(run --menu-id "windows-$setting" --title "$label" --subtitle "$now" --anchor "$menu_anchor" --width 460 --no-search --output id --stdin-format tsv)
  (( no_toggle )) && margs+=(--no-toggle)
  (( dry )) && margs+=(--dry-run)
  (( as_json )) && margs+=(--json)
  if (( dry )); then
    printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}"
    return $?
  fi
  pick=$(printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}") || return 1
  [[ -n $pick ]] || return 1
  if [[ $pick == "$now" ]]; then
    notify "$label" "$label is already set to $now"
  else
    save "$setting" "$pick" 0
  fi
  return 0
}

if [[ $start != menu ]]; then
  choose "$(setting_key "$start")" 0
  exit $?
fi

declare -a keys=(title-bars focus-on-hover) rows=() margs=()
while true; do
  rows=()
  for key in "${keys[@]}"; do
    now=$(current "$key")
    rows+=("$key"$'\t'"$(setting_label "$key")"$'\t'"$(describe "$key" "$now")"$'\t'"preferences-system-windows"$'\t'""$'\t'"$now")
  done
  margs=(run --menu-id windows --title "Windows" --anchor "$menu_anchor" --width 460 --no-search --output id --stdin-format tsv)
  (( dry )) && margs+=(--dry-run)
  (( as_json )) && margs+=(--json)
  if (( dry )); then
    printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}"
    exit $?
  fi
  pick=$(printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}") || exit 0
  [[ -n $pick ]] || exit 0
  choose "$pick" 1 || true
done
