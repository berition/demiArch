#!/usr/bin/env bash
# The power menu: the bar's ⏻ button and Super+Escape. It is a toggle: when it is open, the
# same button or key closes it, so power menus never stack. An open app drawer is replaced by
# the power menu. It is a rofi dmenu in the launcher's theme, so a click outside
# it closes it too. The lock never waits: a press while another toggle is still deciding
# does nothing.
#
#   power.sh                    the power menu, centred (Super+Escape)
#   power.sh --anchor northeast the power menu flush in that true screen corner, over the bar (the bar's
#                               power button, demiArch #51)
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
uid=$(id -u)

# --anchor CORNER (the bar's power button) opens the menu in that corner; none means centred.
# shellcheck source=core/desktops/shared/hypr/rofi-anchor.sh
source "$here/rofi-anchor.sh"
rofi_anchor_take "$@"

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if "$here/launcher.sh" running "-dmenu -p Power"; then
  pkill -u "$uid" -x rofi 2>/dev/null
  exit 0
fi
# An open app drawer (rofi) is replaced by the power menu.
pkill -u "$uid" -x rofi 2>/dev/null
exec 9>&-

"$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)
rofi_anchor_theme

# The launcher's rofi theme, narrower, five rows and the prompt in place of the search hint.
# rofi 2 rejects an auto height (that is the parser error on the power menu). A height of
# 0px sizes the window to the rows; the launcher theme's 420px would otherwise stay.
# fixed-height false keeps the list at the entries.
choice=$(printf '%s\n' "Lock" "Log out" "Restart" "Shut down" "Sleep" \
  | rofi -dmenu -p Power -no-custom -i "${rofi_anchor_args[@]}" \
      -theme-str 'window { width: 280px; height: 0px; } listview { lines: 5; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: ""; }' "${rofi_anchor_late_args[@]}") || exit 0

case $choice in
  "Lock")      loginctl lock-session ;;
  "Log out")   hyprctl dispatch 'hl.dsp.exit()' ;;
  "Restart")   systemctl reboot ;;
  "Shut down") systemctl poweroff ;;
  "Sleep")     systemctl suspend ;;
esac
