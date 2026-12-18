#!/usr/bin/env bash
# Rofi placement for the demiArch menus (demiArch #51). Sourced by launcher.sh, settings.sh
# and power.sh, never run on its own.
#
# A menu opened with a keyboard shortcut stays in the centre of the screen, where the theme
# (rofi/theme.rasi: location: center) puts it. A menu opened by clicking a Waybar button is
# started with "--anchor CORNER", and then opens in that corner, just past the bar the button
# is in, flush with the screen edge like the edge-anchored pills:
#   launcher.sh --anchor southwest   bottom-left Apps button (custom/start)
#   settings.sh --anchor northwest   top-left dA button (custom/settings)
#   power.sh --anchor northeast      top-right power button (custom/power)
#
# The placement is one more rofi -theme-str, which rofi merges with the menu's own -theme-str
# (width, height), so the menus keep their size and click-outside behaviour, and the backdrop
# (rofi-backdrop.py) still covers the whole screen whatever the placement.
#
# The offset is the bar height from waybar/config.jsonc (44), without a "px" unit: rofi 1.7.x
# reads a negative pixel value such as -44px as a huge unsigned number, while a plain negative
# number works.

# shellcheck disable=SC2034  # rofi_anchor is read by the scripts that source this file
rofi_anchor=center
rofi_anchor_args=()
rofi_anchor_rest=()

# rofi_anchor_take "$@": sets rofi_anchor from "--anchor CORNER" or "--anchor=CORNER" and puts
# the other arguments in rofi_anchor_rest. An unknown corner is reported and ignored (centre).
rofi_anchor_take() {
  rofi_anchor=center
  rofi_anchor_rest=()
  local value
  while (( $# )); do
    case $1 in
      --anchor|--anchor=*)
        if [[ $1 == --anchor ]]; then value=${2:-}; (( $# < 2 )) || shift; else value=${1#--anchor=}; fi
        case $value in
          center|north|south|east|west|northwest|northeast|southwest|southeast) rofi_anchor=$value ;;
          *) echo "${0##*/}: unknown anchor '${value}', opening centred" >&2 ;;
        esac ;;
      *) rofi_anchor_rest+=("$1") ;;
    esac
    shift
  done
  return 0
}

# rofi_anchor_gap: the distance from the screen edge to the inner edge of a bar, the bar
# height in waybar/config.jsonc (both bars use the same height), or 44 when it cannot be read.
rofi_anchor_gap() {
  local config gap
  config=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../waybar/config.jsonc
  [[ -f $config ]] || config=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/config.jsonc
  gap=$(sed 's://.*::' "$config" 2>/dev/null | tr -d '\n' | grep -o '"height" *: *[0-9]\+' | head -n 1 | grep -o '[0-9]\+$')
  [[ $gap =~ ^[0-9]+$ ]] && (( gap > 0 )) || gap=44
  printf '%s' "$gap"
}

# rofi_anchor_theme: sets rofi_anchor_args to the rofi arguments for rofi_anchor (none for
# centre, so a keyboard launch runs exactly as before).
rofi_anchor_theme() {
  local gap x=0 y=0
  rofi_anchor_args=()
  [[ $rofi_anchor != center ]] || return 0
  gap=$(rofi_anchor_gap)
  case $rofi_anchor in
    north|northwest|northeast) y=$gap ;;
    south|southwest|southeast) y=-$gap ;;
  esac
  case $rofi_anchor in
    west) x=$gap ;;
    east) x=-$gap ;;
  esac
  rofi_anchor_args=(-theme-str "window { location: $rofi_anchor; anchor: $rofi_anchor; x-offset: $x; y-offset: $y; }")
}
