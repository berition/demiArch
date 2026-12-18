#!/usr/bin/env bash
# The dA settings menu (the dA button in the top-left panel). A rofi dmenu in the launcher's
# theme, like the power menu: a click outside it closes it. It lists the keys (the cheatsheet
# dA used to open directly) and Display settings (display.sh, demiArch #27).
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
uid=$(id -u)

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if "$here/launcher.sh" running "-dmenu -p demiArch"; then
  pkill -u "$uid" -x rofi 2>/dev/null
  exit 0
fi
# An open app drawer or power menu (rofi) is replaced by the settings menu.
pkill -u "$uid" -x rofi 2>/dev/null
exec 9>&-

"$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)

choice=$(printf '%s\n' "Keys" "Display settings" \
  | rofi -dmenu -p demiArch -no-custom -i \
      -theme-str 'window { width: 280px; height: 0px; } listview { lines: 2; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: ""; }') || exit 0

case $choice in
  "Keys") exec ghostty --class=org.demiarch.float -e less "$here/cheatsheet.txt" ;;
  "Display settings") exec "$here/display.sh" ;;
esac
