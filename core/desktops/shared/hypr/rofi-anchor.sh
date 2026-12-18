#!/usr/bin/env bash
# Rofi placement for the demiArch menus (demiArch #51, #59). Sourced by launcher.sh, settings.sh
# and power.sh, never run on its own.
#
# A menu opened with a keyboard shortcut stays in the centre of the screen, where the theme
# (rofi/theme.rasi: location: center, border-radius: 7px on all four corners) puts it. A menu
# opened by clicking a Waybar button is started with "--anchor CORNER", and then opens flush in
# that corner (#59): Waybar already reserves its bar height as exclusive space, and rofi's
# surface stays out of that space, so the corner of rofi's area is already the inner edge of
# the bar at the screen edge. No extra offset is added (the bar-height offset of #51 pushed the
# menu a second bar height away from the corner):
#   launcher.sh --anchor southwest   bottom-left Apps button (custom/start)
#   settings.sh --anchor northwest   top-left dA button (custom/settings)
#   power.sh --anchor northeast      top-right power button (custom/power)
#
# A corner-anchored menu also gets the edge-anchored corner rounding of the Waybar pills (#45):
# every corner that touches a screen edge (or the bar at that edge) is square, and only the
# corner facing into the screen keeps the theme's 7px rounding. Edge anchors (north, south,
# east, west) square both corners on their edge. Clockwise from the top left:
#   northwest  0 0 7px 0      northeast  0 0 0 7px
#   southwest  0 7px 0 0      southeast  7px 0 0 0
#   north      0 0 7px 7px    south      7px 7px 0 0
#   west       0 7px 7px 0    east       7px 0 0 7px
#
# The placement is one more rofi -theme-str, which rofi merges with the menu's own -theme-str
# (width, height; neither sets location or border-radius), so the menus keep their size and
# click-outside behaviour, and the backdrop (rofi-backdrop.py) still covers the whole screen
# whatever the placement.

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

# rofi_anchor_theme: sets rofi_anchor_args to the rofi arguments for rofi_anchor (none for
# centre, so a keyboard launch runs exactly as before).
rofi_anchor_theme() {
  local radius=
  rofi_anchor_args=()
  case $rofi_anchor in
    northwest) radius='0 0 7px 0' ;;
    northeast) radius='0 0 0 7px' ;;
    southwest) radius='0 7px 0 0' ;;
    southeast) radius='7px 0 0 0' ;;
    north)     radius='0 0 7px 7px' ;;
    south)     radius='7px 7px 0 0' ;;
    west)      radius='0 7px 7px 0' ;;
    east)      radius='7px 0 0 7px' ;;
    *) return 0 ;;
  esac
  rofi_anchor_args=(-theme-str "window { location: $rofi_anchor; anchor: $rofi_anchor; x-offset: 0; y-offset: 0; border-radius: $radius; }")
}
