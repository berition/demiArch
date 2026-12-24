#!/usr/bin/env bash
# The app drawer (rofi): Super+Space, Super+R and the bar's Apps button. It is a toggle: when
# the drawer is open, the same key or button closes it, so drawers never stack. A power menu
# that is open is replaced by the drawer. The lock never waits: a press while another toggle
# is still deciding does nothing.
#
#   launcher.sh          open the drawer, or close it when it is open
#   launcher.sh --anchor southwest
#                        open the drawer flush in that true screen corner, over the bar (the bar's Apps
#                        button, demiArch #51). Without --anchor it opens centred.
#   launcher.sh running ARGS
#                        exit 0 when a launcher of this account (rofi: the app drawer or the
#                        power menu) started with ARGS is open (power.sh uses this)
set -uo pipefail

uid=$(id -u)
here=$(dirname "$(readlink -f "$0")")

# --anchor CORNER (the bar's Apps button) opens the drawer in that corner; none means centred.
# shellcheck source=core/desktops/shared/hypr/rofi-anchor.sh
source "$here/rofi-anchor.sh"
rofi_anchor_take "$@"
set -- "${rofi_anchor_rest[@]}"

# running_launcher [ARGS]: a rofi of this account is open; with ARGS, only one whose
# command line contains ARGS ("-show drun" is the drawer, "-dmenu -p Power" the power
# menu).
running_launcher() {
  local pid cmd
  for pid in $(pgrep -u "$uid" -x rofi); do
    cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null) || continue
    [[ -z ${1:-} || " $cmd " == *" $1 "* ]] && return 0
  done
  return 1
}

# close_launchers: close this account's open rofi.
close_launchers() { pkill -u "$uid" -x rofi 2>/dev/null; }

if [[ ${1:-} == running ]]; then
  shift
  running_launcher "$*"
  exit
fi

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if running_launcher "-show drun"; then
  close_launchers
  exit 0
fi

# The power menu is open: close it first.
close_launchers
exec 9>&-
"$(dirname "$(readlink -f "$0")")/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)
rofi_anchor_theme
# South anchors put their placement (with the bottom-up layout, #105) in rofi_anchor_late_args.
# Apps started from the drawer inherit its corner, so a rofi menu among them (Update
# channel) opens in the same corner (#167).
export DEMIARCH_ROFI_ANCHOR=$rofi_anchor
exec rofi -show drun "${rofi_anchor_args[@]}" "${rofi_anchor_late_args[@]}"
