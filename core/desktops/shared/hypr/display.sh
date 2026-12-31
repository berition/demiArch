#!/usr/bin/env bash
# Displays: native GTK3 multi-monitor settings app and CLI for Hyprland (demiArch #289).
# Opened from the dA Settings Hub (settings.sh) and the app launcher. Replaces the old rofi
# display menu with displays.py while keeping the command-line entry point at display.sh.
#
#   display.sh                       open the Displays GTK window
#   display.sh status [--json]       current monitors, matched profile, config path, last action
#   display.sh last                  print the last recorded action
#   display.sh list                  enabled monitors (NAME<TAB>MODE<TAB>SCALE<TAB>DESC)
#   display.sh resolutions NAME      supported resolutions for NAME, largest first
#   display.sh rates NAME WxH        supported refresh rates for NAME at WxH, fastest first
#   display.sh set NAME [OPTIONS]    change monitor settings (--dry-run, --no-confirm, --confirm)
#   display.sh enable NAME           enable a disabled output (--dry-run)
#   display.sh disable NAME          disable an output (--dry-run)
#   display.sh primary NAME          mark NAME as primary (--dry-run)
#   display.sh mirror NAME SOURCE    mirror NAME onto SOURCE (--dry-run)
#   display.sh extend NAME           switch NAME back to extended mode (--dry-run)
#   display.sh arrange NAME=XxY ...  set monitor positions (--normalize, --dry-run)
#   display.sh apply NAME MODE SCALE apply mode and scale with revert countdown (--no-confirm)
#   display.sh reset [NAME]          remove saved overrides for NAME or all monitors
#   display.sh profiles [SUBCMD]     list, match, save, apply, or delete hardware-set profiles
#   display.sh identify [--seconds N] show on-screen monitor badges (--dry-run)
#   display.sh hotplug [apply|watch] apply matching profile once or watch Hyprland events
#
# Changes are applied live with "hyprctl eval 'hl.monitor({ ... })'" and saved to
# ~/.config/hypr/display.lua, which hyprland.lua loads right after hardware.lua.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
app=$here/displays.py

die() { echo "display.sh: $*" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || die "python3 is needed"
[[ -f $app ]] || die "displays.py is missing next to display.sh"

# Strip optional --anchor CORNER passed by hub/bar launchers when opening the GUI window.
if [[ ${1:-} == --anchor ]]; then
  shift 2 2>/dev/null || shift $#
fi

if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
  # Open this panel as a page of the combined Settings window (#661).
  unset DEMIARCH_ROFI_ANCHOR
  exec python3 "$here/settings-window.py" displays
fi
exec python3 "$app" "$@"
