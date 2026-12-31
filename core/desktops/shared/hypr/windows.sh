#!/usr/bin/env bash
# Windows settings (#274, #339): window behavior, opened from the dA Settings Hub
# (settings.sh) and the main launcher. A native GTK3 + gtk-layer-shell menu (demiarch_menu.py), like Update
# channel, that replaced the standalone Title bars entry. It lists three settings with their
# current choice; picking one opens its choices, and Escape there goes back to this page.
#
#   windows.sh [--anchor CORNER]    the Windows page, centred, or in CORNER with --anchor (#167)
#   windows.sh status              all settings, the desktop mode, and the follow_mouse it gets
#   windows.sh get [SETTING]       one setting (title-bars, focus-on-hover, or follow-dragged-window), or all
#   windows.sh set SETTING VALUE [--dry-run]
#                                  save VALUE for SETTING and reload Hyprland or demiarch-bar;
#                                  --dry-run only prints what would change
#   windows.sh title-bars [--anchor CORNER]
#                                  the Title bars choices (same as titlebars.sh)
#   windows.sh focus-on-hover [--anchor CORNER]
#                                  the Focus on hover choices
#   windows.sh follow-dragged-window
#                                  open Bar settings, where Follow dragged window is now
#   windows.sh layout [status | get [KEY] | set KEY VALUE [--dry-run] | reset [KEY] [--dry-run]
#                      | dump | defaults]
#                                  the tiling layout and its options (#386, tiling-layout.py)
#
# SETTING is title-bars, focus-on-hover, or follow-dragged-window.
#   Title bars (hyprbars), saved in ~/.config/demiarch/hyprbars, default floating:
#     the modes that show window title bars (both, tiling, floating, or never).
#   Focus on hover (Hyprland input:follow_mouse), saved in ~/.config/demiarch/focus-on-hover,
#   default tiling: the modes where moving the mouse over a window focuses it (follow_mouse 1).
#     The other mode keeps click-to-focus (follow_mouse 2).
#   Follow dragged window, saved in ~/.config/demiarch/bar.json (follow_dragged_window),
#   default never: whether dragging a taskbar window card to another workspace switches the
#     active workspace to follow it (never, empty, or always).
#   Tiling layout (#386), saved in ~/.config/demiarch/tiling-layout, default dwindle:
#     dwindle, master, scrolling, or monocle, plus every layout option of Hyprland 0.57.2
#     (layout:*, dwindle:*, master:*, scrolling:*). Existing installs without a saved layout
#     use dwindle; nothing is migrated to master.
# mode-common.lua reads hyprbars, focus-on-hover and tiling-layout on every start and reload,
# and demiarch-bar reloads bar.json on SIGUSR2, so changes apply immediately.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
bar_py=$here/demiarch-bar.py
config_dir=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch
state_dir=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "$1" "$2" 2>/dev/null; return 0; }

die() { echo "windows.sh: $*" >&2; exit 1; }

# setting_key NAME: the canonical setting name, or nothing.
setting_key() {
  case ${1:-} in
    title-bars|titlebars|title_bars) printf 'title-bars' ;;
    focus-on-hover|focus|follow-mouse|focus_on_hover) printf 'focus-on-hover' ;;
    follow-dragged-window|follow_dragged_window|follow-drag|follow_drag|drag-follow|drag_follow)
      printf 'follow-dragged-window' ;;
  esac
}

setting_file() {
  case $1 in
    title-bars) printf '%s/hyprbars' "$config_dir" ;;
    focus-on-hover) printf '%s/focus-on-hover' "$config_dir" ;;
    follow-dragged-window) printf '%s/bar.json' "$config_dir" ;;
  esac
}

setting_default() {
  case $1 in
    title-bars) printf 'floating' ;;
    focus-on-hover) printf 'tiling' ;;
    follow-dragged-window) printf 'never' ;;
  esac
}

setting_label() {
  case $1 in
    layout) printf 'Tiling layout' ;;
    title-bars) printf 'Title bars' ;;
    focus-on-hover) printf 'Focus on hover' ;;
    follow-dragged-window) printf 'Follow dragged window' ;;
  esac
}

normalize_value() {
  local setting=$1 value=${2:-}
  if [[ $setting == follow-dragged-window ]]; then
    case $value in
      never) printf 'never' ;;
      empty|when-empty|when_empty) printf 'empty' ;;
      always) printf 'always' ;;
    esac
  else
    case $value in
      both|tiling|floating|never) printf '%s' "$value" ;;
    esac
  fi
}

# current SETTING: the saved choice, or the default when none is saved or it is not valid.
current() {
  local setting=$1 file saved='' norm=''
  if [[ $setting == follow-dragged-window ]]; then
    if [[ -r $bar_py ]] && command -v python3 >/dev/null 2>&1; then
      saved=$(python3 "$bar_py" get follow_dragged_window 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)
    fi
  else
    file=$(setting_file "$setting")
    [[ -r $file ]] && saved=$(head -n 1 "$file" | tr -d '[:space:]' || true)
  fi
  norm=$(normalize_value "$setting" "$saved")
  if [[ -n $norm ]]; then printf '%s' "$norm"; else setting_default "$setting"; fi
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

layout_describe() {
  case $1 in
    dwindle)   printf 'Split each new window into the remaining space (default)' ;;
    master)    printf 'One master window with the other windows stacked beside it' ;;
    scrolling) printf 'Columns in a row that scrolls sideways' ;;
    monocle)   printf 'One window at a time, filling the workspace' ;;
    *)         printf '%s' "$1" ;;
  esac
}

choice_label() {
  local setting=$1 value=$2
  if [[ $setting == layout ]]; then
    printf '%s' "$value"
  elif [[ $setting == follow-dragged-window ]]; then
    case $value in
      never)  printf 'Never' ;;
      empty)  printf 'When workspace is left empty' ;;
      always) printf 'Always' ;;
      *)      printf '%s' "$value" ;;
    esac
  else
    printf '%s' "$value"
  fi
}

describe() {
  local setting=$1 value=$2
  if [[ $setting == layout ]]; then
    layout_describe "$value"
  elif [[ $setting == title-bars ]]; then
    case $value in
      floating) printf 'Floating mode only (default)' ;;
      tiling)   printf 'Tiling mode only' ;;
      both)     printf 'Both Floating and Tiling modes' ;;
      never)    printf 'Never show title bars' ;;
    esac
  elif [[ $setting == follow-dragged-window ]]; then
    case $value in
      never)  printf 'Stay on the current workspace when dragging a window away (default)' ;;
      empty)  printf 'Follow only when the workspace is left empty' ;;
      always) printf 'Always switch to the destination workspace when dragging a window' ;;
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
  local mode tb fh fd
  mode=$(current_mode)
  tb=$(current title-bars)
  fh=$(current focus-on-hover)
  fd=$(current follow-dragged-window)
  printf 'Title bars: %s\n' "$tb"
  printf 'Focus on hover: %s\n' "$fh"
  printf 'Follow dragged window: %s\n' "$fd"
  printf 'Layout: %s\n' "$(python3 "$layout_py" get layout 2>/dev/null || printf 'dwindle')"
  printf 'Mode: %s\n' "$mode"
  printf 'follow_mouse: %s\n' "$(follow_mouse "$fh" "$mode")"
}

in_hyprland() { [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null; }

# save SETTING VALUE DRY: validate, then write the file and reload Hyprland or demiarch-bar unless DRY is 1.
save() {
  local setting=$1 value=${2:-} dry=${3:-0} file tmp label norm cur
  label=$(setting_label "$setting")
  norm=$(normalize_value "$setting" "$value")
  if [[ -z $norm ]]; then
    if [[ $setting == follow-dragged-window ]]; then
      echo "windows.sh: invalid $label choice '$value' (expected: never, empty, always)" >&2
    else
      echo "windows.sh: invalid $label choice '$value' (expected: both, tiling, floating, never)" >&2
    fi
    return 1
  fi
  value=$norm
  cur=$(current "$setting")
  if [[ $setting == follow-dragged-window ]]; then
    if (( dry )); then
      if [[ $cur == "$value" ]]; then
        printf 'dry-run: %s is already %s; nothing would change\n' "$label" "$value"
      else
        printf 'dry-run: would set %s from %s to %s and reload demiarch-bar\n' "$label" "$cur" "$value"
      fi
      return 0
    fi
    [[ -r $bar_py ]] || { echo "windows.sh: demiarch-bar.py not found" >&2; return 1; }
    python3 "$bar_py" set follow_dragged_window "$value" >/dev/null || return 1
    notify "$label" "$label: $value ($(describe "$setting" "$value"))"
    return 0
  fi
  file=$(setting_file "$setting")
  if (( dry )); then
    if [[ $cur == "$value" ]]; then
      printf 'dry-run: %s is already %s; nothing would change\n' "$label" "$value"
    else
      printf 'dry-run: would set %s from %s to %s and reload Hyprland\n' "$label" "$cur" "$value"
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
# shellcheck source-path=SCRIPTDIR
# shellcheck source=menu-helper.sh
. "$here/menu-helper.sh"

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/windows-settings.py ]]; then
    if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
      # Open this panel as a page of the combined Settings window (#661).
      unset DEMIARCH_ROFI_ANCHOR
      exec python3 "$here/settings-window.py" windows
    fi
    exec python3 "$here/windows-settings.py" "$@"
  fi
  die "python3 or windows-settings.py is missing, so the Windows settings window cannot open"
}

layout_py=$here/tiling-layout.py

# layout_cmd ARGS: run tiling-layout.py, then reload Hyprland when a change was saved.
layout_cmd() {
  local rc
  [[ -r $layout_py ]] || die "tiling-layout.py is missing"
  command -v python3 >/dev/null || die "python3 is missing"
  python3 "$layout_py" "$@" || { rc=$?; return "$rc"; }
  case ${1:-status} in
    set|reset)
      if [[ " $* " != *" --dry-run "* ]] && in_hyprland; then
        hyprctl reload >/dev/null 2>&1 || true
      fi ;;
  esac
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
  echo "usage: windows.sh [settings [--dump] | menu | --anchor CORNER | status | last | get [SETTING] | set SETTING VALUE [--dry-run] | title-bars | focus-on-hover | follow-dragged-window | layout ...]" >&2
}

# Default invocation opens the full centered GTK3 settings window (#326).
# Explicit non-center --anchor, "menu", "title-bars", "focus-on-hover", "follow-dragged-window", or --dry-run keeps the popup menu.
cmd=${1:-}
if [[ -z $cmd ]]; then
  if (( dry )) || { (( anchor_given )) && [[ $menu_anchor != center ]]; }; then
    cmd=menu
  else
    cmd=settings
  fi
fi

if [[ $cmd == layout || $cmd == tiling-layout ]]; then
  shift
  if (( $# == 0 )); then set -- status; fi
  layout_args=("$@")
  (( dry )) && layout_args+=(--dry-run)
  layout_cmd "${layout_args[@]}"
  exit $?
fi

direct_key=$(setting_key "$cmd")
if (( dry )) && [[ $cmd != set && $cmd != menu && $cmd != settings && -z $direct_key ]]; then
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
      printf 'follow-dragged-window: %s\n' "$(current follow-dragged-window)"
      printf 'layout: %s\n' "$(python3 "$layout_py" get layout 2>/dev/null || printf 'dwindle')"
    else
      key=$(setting_key "$2")
      [[ -n $key ]] || die "unknown setting '$2' (expected: title-bars, focus-on-hover, follow-dragged-window)"
      current "$key"; echo
    fi
    exit ;;
  set)
    key=$(setting_key "${2:-}")
    [[ -n $key ]] || die "unknown setting '${2:-}' (expected: title-bars, focus-on-hover, follow-dragged-window)"
    (( $# == 3 )) || die "set needs a setting and a value"
    save "$key" "$3" "$dry"; exit ;;
  menu) ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *)
    if [[ -n $direct_key ]]; then
      :
    else
      usage; exit 1
    fi ;;
esac
start=${direct_key:-$cmd}

# choose SETTING [NO_TOGGLE]: the choices of one setting, with the current one marked.
# Returns 1 when the menu was closed without a choice (back to the Windows page).
choose() {
  local setting=$1 no_toggle=${2:-0} label now pick badge
  local -a names=(floating tiling both never) rows=() margs=()
  if [[ $setting == focus-on-hover ]]; then
    names=(tiling floating both never)
  elif [[ $setting == follow-dragged-window ]]; then
    names=(never empty always)
  elif [[ $setting == layout ]]; then
    names=(dwindle master scrolling monocle)
  fi
  label=$(setting_label "$setting")
  if [[ $setting == layout ]]; then
    now=$(python3 "$layout_py" get layout 2>/dev/null || printf 'dwindle')
  else
    now=$(current "$setting")
  fi
  for name in "${names[@]}"; do
    badge=""
    [[ $name == "$now" ]] && badge="current"
    rows+=("$name"$'\t'"$(choice_label "$setting" "$name")"$'\t'"$(describe "$setting" "$name")"$'\t'"preferences-system-windows"$'\t'""$'\t'"$badge")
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
  elif [[ $setting == layout ]]; then
    layout_cmd set layout "$pick" >/dev/null
  else
    save "$setting" "$pick" 0
  fi
  return 0
}

if [[ $start == follow-dragged-window ]]; then
  if (( dry )); then
    echo "Follow dragged window is in Bar settings (bar.sh settings)"
    exit 0
  fi
  exec bash "$here/bar.sh" settings
fi

if [[ $start != menu ]]; then
  choose "$start" 0
  exit $?
fi

declare -a keys=(title-bars focus-on-hover layout) rows=() margs=()
while true; do
  rows=()
  for key in "${keys[@]}"; do
    if [[ $key == layout ]]; then
      now=$(python3 "$layout_py" get layout 2>/dev/null || printf 'dwindle')
      rows+=("$key"$'	'"Tiling layout"$'	'"$(layout_describe "$now")"$'	'"preferences-system-windows"$'	'""$'	'"$now")
      continue
    fi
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
