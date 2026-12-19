#!/usr/bin/env bash
# Rofi placement for the demiArch menus (demiArch #51, #59). Sourced by launcher.sh, settings.sh
# and power.sh, never run on its own.
#
# A menu opened with a keyboard shortcut stays in the centre of the screen, where the theme
# (rofi/theme.rasi: location: center, border-radius: 7px and the 3px border on all four sides)
# puts it. A menu opened by clicking a Waybar button is started with "--anchor CORNER", and
# then opens flush in the true screen corner, over the bar:
#   launcher.sh --anchor southwest   bottom-left Apps button (custom/start)
#   settings.sh --anchor northwest   top-left dA button (custom/settings)
#   power.sh --anchor northeast      top-right power button (custom/power)
#
# Why an offset is needed: rofi runs with click-to-exit (the default), and on Wayland that puts
# rofi on a screen-sized layer surface with exclusive zone 0, so Hyprland keeps it out of the
# space the bars reserve. With offset 0 the corner of that surface is the inner edge of the bar
# (#59), not the screen corner. rofi has no option to set exclusive zone -1 (only the theme's
# full-screen window mode does, which makes the window the whole screen and broke click-outside,
# #29), and in click-to-exit mode rofi ignores x-offset/y-offset for the surface and draws the
# menu inside it, where a negative offset would be cut off at the surface edge.
#
# So an anchored menu runs with -no-click-to-exit. Then rofi's layer surface is the menu box
# itself, and x-offset/y-offset become the surface's layer-shell margins, which Hyprland applies
# without clamping: a negative margin moves the box past the edge of the usable area into the
# bar's space. The offset is the bar height from waybar/config.jsonc (44), without a "px" unit:
# rofi reads a negative pixel value such as -44px as a huge unsigned number, while a plain
# negative number works. Positive y-offset moves down, so:
#   north, northwest, northeast   y-offset: -44   (up, into the top bar's space)
#   south, southwest, southeast   y-offset: 44    (down, into the bottom bar's space)
#   east, west                    y-offset: 0     (centred between the two equal bars)
# There are no side bars, so x-offset stays 0.
# A click outside the menu then lands on the backdrop (rofi-backdrop.py), a transparent layer
# on the top layer that covers the whole screen while rofi is open and closes rofi on a click.
#
# A corner-anchored menu also gets the edge-anchored look of the Waybar pills (#45, #69):
# every corner that touches a screen edge is square, and only the corner facing into the
# screen keeps the theme's 7px rounding; the border on every side that touches a screen edge
# is hidden (0), and the sides facing into the screen keep the theme's 3px border. Edge
# anchors (north, south, east, west) do the same on both corners and the whole side of their
# edge. Clockwise from the top left (border-radius), and clockwise from the top (border):
#   northwest  0 0 7px 0      0 3px 3px 0        northeast  0 0 0 7px      0 0 3px 3px
#   southwest  0 7px 0 0      3px 3px 0 0        southeast  7px 0 0 0      3px 0 0 3px
#   north      0 0 7px 7px    0 3px 3px 3px      south      7px 7px 0 0    3px 3px 0 3px
#   west       0 7px 7px 0    3px 3px 3px 0      east       7px 0 0 7px    3px 0 3px 3px
#
# The placement is one more rofi -theme-str plus -no-click-to-exit, and rofi merges the
# -theme-str with the menu's own -theme-str (width, height; neither sets location, offsets,
# border or border-radius), so the menus keep their size.
#
# Bottom-anchored menus (south, southwest, southeast, e.g. launcher.sh --anchor southwest from
# the bottom-left Apps button) also lay out bottom-up, so the search bar sits at the bottom
# next to the button and cursor and the list fills from the bottom (#105):
#   mainbox { children: [ listview, inputbar ]; }   search bar below the list
#   listview { reverse: true; fixed-height: true; } items from the bottom, also when filtered
#   inputbar { margin: 0 2px 10px 2px; }             the theme's 10px 2px 0 2px, mirrored
# rofi lets a later -theme-str win per property, and settings.sh and power.sh pass their own
# -theme-str with "listview { ... fixed-height: false; }" after the placement. So for south
# anchors the placement goes into rofi_anchor_late_args, which those scripts pass after their
# own -theme-str, instead of rofi_anchor_args. Centred, north and side anchors keep the
# theme's top-down layout.

# shellcheck disable=SC2034  # rofi_anchor is read by the scripts that source this file
rofi_anchor=center
rofi_anchor_args=()
# shellcheck disable=SC2034  # rofi_anchor_late_args is read by the scripts that source this file
rofi_anchor_late_args=()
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

# rofi_anchor_bar: the bar height in waybar/config.jsonc (both bars use the same height), the
# distance from the inner edge of a bar to the screen edge, or 44 when it cannot be read.
rofi_anchor_bar() {
  local config bar
  config=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../waybar/config.jsonc
  [[ -f $config ]] || config=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/config.jsonc
  bar=$(sed 's://.*::' "$config" 2>/dev/null | tr -d '\n' | grep -o '"height" *: *[0-9]\+' | head -n 1 | grep -o '[0-9]\+$')
  [[ $bar =~ ^[0-9]+$ ]] && (( bar > 0 )) || bar=44
  printf '%s' "$bar"
}

# rofi_anchor_theme: sets rofi_anchor_args to the rofi arguments for rofi_anchor (none for
# centre, so a keyboard launch runs exactly as before).
rofi_anchor_theme() {
  local radius="" border="" y=0 bar bottom_up=""
  rofi_anchor_args=()
  rofi_anchor_late_args=()
  case $rofi_anchor in
    northwest) radius='0 0 7px 0';   border='0 3px 3px 0' ;;
    northeast) radius='0 0 0 7px';   border='0 0 3px 3px' ;;
    southwest) radius='0 7px 0 0';   border='3px 3px 0 0' ;;
    southeast) radius='7px 0 0 0';   border='3px 0 0 3px' ;;
    north)     radius='0 0 7px 7px'; border='0 3px 3px 3px' ;;
    south)     radius='7px 7px 0 0'; border='3px 3px 0 3px' ;;
    west)      radius='0 7px 7px 0'; border='3px 3px 3px 0' ;;
    east)      radius='7px 0 0 7px'; border='3px 0 3px 3px' ;;
    *) return 0 ;;
  esac
  case $rofi_anchor in
    north|northwest|northeast) bar=$(rofi_anchor_bar); y=-$bar ;;
    south|southwest|southeast) bar=$(rofi_anchor_bar); y=$bar ;;
  esac
  case $rofi_anchor in
    south|southwest|southeast)
      bottom_up=' mainbox { children: [ listview, inputbar ]; } listview { reverse: true; fixed-height: true; } inputbar { margin: 0 2px 10px 2px; }'
      rofi_anchor_late_args=(-no-click-to-exit -theme-str "window { location: $rofi_anchor; anchor: $rofi_anchor; x-offset: 0; y-offset: $y; border-radius: $radius; border: $border; }$bottom_up")
      return 0 ;;
  esac
  rofi_anchor_args=(-no-click-to-exit -theme-str "window { location: $rofi_anchor; anchor: $rofi_anchor; x-offset: 0; y-offset: $y; border-radius: $radius; border: $border; }")
}
