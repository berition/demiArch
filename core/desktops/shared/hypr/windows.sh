#!/usr/bin/env bash
# Windows settings (#274): per-mode window behavior, opened from the dA Settings Hub
# (settings.sh) and the main launcher. A rofi dmenu in the launcher's theme, like Update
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

# --anchor CORNER (#167): open in the corner of the rofi menu that launched us.
anchor_given=0
for arg in "$@"; do
  [[ $arg == --anchor || $arg == --anchor=* ]] && anchor_given=1
done
# shellcheck source=core/desktops/shared/hypr/rofi-anchor.sh
source "$here/rofi-anchor.sh"
rofi_anchor_take "$@"
set -- "${rofi_anchor_rest[@]}"
if (( ! anchor_given )) && [[ -n ${DEMIARCH_ROFI_ANCHOR:-} ]]; then
  rofi_anchor_take --anchor "$DEMIARCH_ROFI_ANCHOR"
fi

usage() {
  echo "usage: windows.sh [--anchor CORNER] | status | get [SETTING] | set SETTING VALUE [--dry-run] | title-bars | focus-on-hover" >&2
}

dry=0
declare -a args=()
for arg in "$@"; do
  case $arg in
    --dry-run|dry-run) dry=1 ;;
    *) args+=("$arg") ;;
  esac
done
set -- "${args[@]}"
if (( dry )) && [[ ${1:-} != set ]]; then
  die "--dry-run goes with set SETTING VALUE"
fi

case ${1:-menu} in
  status)
    (( $# == 1 )) || die "status takes no arguments"
    status; exit ;;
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
start=${1:-menu}

# Clean up the backdrop handoff marker left by the Settings Hub or app drawer (#196).
handoff=${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$(id -u)
trap 'rm -f "$handoff"' EXIT

command -v rofi >/dev/null || die "rofi is not installed"

rofi_menu() {
  local prompt=$1 lines=$2
  shift 2
  printf '%s\n' "$@" \
    | rofi -dmenu -i -no-custom -format i -p "$prompt" \
        "${rofi_anchor_args[@]}" \
        -theme-str "window { width: 560px; height: 0px; } listview { lines: $lines; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; }" "${rofi_anchor_late_args[@]}"
}

# choose SETTING: the four choices of one setting, with the current one marked.
# Returns 1 when the menu was closed without a choice (back to the Windows page).
choose() {
  local setting=$1 label now index pick
  local -a names=(floating tiling both never) rows=()
  [[ $setting == focus-on-hover ]] && names=(tiling floating both never)
  label=$(setting_label "$setting")
  now=$(current "$setting")
  for name in "${names[@]}"; do
    if [[ $name == "$now" ]]; then rows+=("$name   $(describe "$setting" "$name")   (current)")
    else rows+=("$name   $(describe "$setting" "$name")")
    fi
  done
  index=$(rofi_menu "$label: $now" "${#names[@]}" "${rows[@]}") || return 1
  [[ $index =~ ^[0-9]+$ && $index -lt ${#names[@]} ]] || return 1
  pick=${names[$index]}
  if [[ $pick == "$now" ]]; then
    notify "$label" "$label is already set to $now"
  else
    save "$setting" "$pick" 0
  fi
  return 0
}

"$here/rofi-backdrop.sh"
rofi_anchor_theme

if [[ $start != menu ]]; then
  choose "$(setting_key "$start")"
  exit 0
fi

declare -a keys=(title-bars focus-on-hover) rows=()
while true; do
  rows=()
  for key in "${keys[@]}"; do
    now=$(current "$key")
    rows+=("$(setting_label "$key")   $now   $(describe "$key" "$now")")
  done
  index=$(rofi_menu "Windows" "${#keys[@]}" "${rows[@]}") || exit 0
  [[ $index =~ ^[0-9]+$ && $index -lt ${#keys[@]} ]] || exit 0
  choose "${keys[$index]}" || true
done
