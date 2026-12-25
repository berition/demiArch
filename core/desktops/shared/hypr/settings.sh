#!/usr/bin/env bash
# The dA Settings Hub (the dA button in the top-left panel; demiArch #34). A launcher-style
# rofi dmenu in the launcher's theme, like the power menu: a click outside it closes it. It
# lists every built-in demiArch settings app from the shared registry, with its icon, and
# typing filters the list by name, description and keywords.
#
#   settings.sh            the Settings Hub
#   settings.sh list       the registered settings apps, one per line:
#                          ID<TAB>NAME<TAB>COMMENT<TAB>ICON<TAB>KEYWORDS
#   settings.sh launch ID  start one registered settings app (its X-demiArch-Action)
#   settings.sh --anchor northwest
#                          the Settings Hub flush in that true screen corner, over the bar (the bar's dA
#                          button, demiArch #51). Without --anchor it opens centred.
#
# The registry is the folder settings-apps/ next to this script's folder in the toolbox
# (core/desktops/shared/settings-apps/): one freedesktop .desktop file per settings app,
# demiarch-ID.desktop. The same files are linked into ~/.local/share/applications by
# "demiarch converge", so the main app launcher (rofi drun) lists them too (demiArch #33).
# Their Exec line calls "settings.sh launch ID", so both places start an app the same way.
# To add a settings app (for example the Wallpaper Manager, demiArch #32), add one
# demiarch-ID.desktop file there with an X-demiArch-Action, and the next converge links it into place.
#
# X-demiArch-Action is what the app runs: "keys" shows the cheatsheet, anything else is a
# command whose first word is looked for next to this script (display.sh). X-demiArch-Order
# (a number, lowest first) sets the place in the hub; entries without it come last, by name.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
# The folder the script was started from (~/.config/hypr), where the cheatsheet of the
# installed mode is linked. Resolving the link would land in shared/hypr, which has none.
invoked=$(cd "$(dirname "$0")" && pwd)
registry=$(dirname "$here")/settings-apps
uid=$(id -u)

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Settings" "$1" 2>/dev/null; return 0; }

# entry_get FILE KEY: the value of KEY in the [Desktop Entry] group, or nothing.
entry_get() {
  awk -v key="$2" '
    /^[[:space:]]*\[/ { inside = ($0 ~ /^[[:space:]]*\[Desktop Entry\][[:space:]]*$/); next }
    inside {
      line = $0
      sub(/^[[:space:]]+/, "", line)
      if (index(line, key) == 1) {
        rest = substr(line, length(key) + 1)
        if (rest ~ /^[[:space:]]*=/) { sub(/^[[:space:]]*=[[:space:]]*/, "", rest); print rest; exit }
      }
    }
  ' "$1"
}

# registry_ids: the registered IDs, in hub order.
registry_ids() {
  local file id order name
  for file in "$registry"/demiarch-*.desktop; do
    [[ -f $file ]] || continue
    [[ $(entry_get "$file" Type) == Application ]] || continue
    [[ $(entry_get "$file" Hidden) == true ]] && continue
    [[ -n $(entry_get "$file" X-demiArch-Action) ]] || continue
    id=$(basename "$file" .desktop); id=${id#demiarch-}
    order=$(entry_get "$file" X-demiArch-Order)
    [[ $order =~ ^[0-9]+$ ]] || order=9999
    name=$(entry_get "$file" Name)
    printf '%05d\t%s\t%s\n' "$order" "$name" "$id"
  done | LC_ALL=C sort -t$'\t' -k1,1n -k2,2 | cut -f3
}

registry_file() { printf '%s/demiarch-%s.desktop' "$registry" "$1"; }

list_apps() {
  local id file
  while read -r id; do
    [[ -n $id ]] || continue
    file=$(registry_file "$id")
    printf '%s	%s	%s	%s	%s
' "$id" "$(entry_get "$file" Name)" \
      "$(entry_get "$file" Comment)" "$(entry_get "$file" Icon)" "$(entry_get "$file" Keywords)"
  done < <(registry_ids)
}

# launch_app ID: start the settings app ID.
launch_app() {
  local id=$1 file action
  [[ $id =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo "settings.sh: not a settings app id: $id" >&2; return 1; }
  file=$(registry_file "$id")
  [[ -f $file ]] || { echo "settings.sh: there is no settings app called $id" >&2; notify "There is no settings app called $id"; return 1; }
  action=$(entry_get "$file" X-demiArch-Action)
  case $action in
    keys) local sheet=$invoked/cheatsheet.txt
          [[ -f $sheet ]] || sheet=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/cheatsheet.txt
          exec ghostty --class=org.demiarch.float -e less "$sheet" ;;
    "")   echo "settings.sh: $id has no X-demiArch-Action" >&2; return 1 ;;
  esac
  local -a words
  read -ra words <<< "$action"
  # The Update channel menu is a rofi too, so it opens in the corner this hub (or the app
  # drawer that started this launch) opened in (#167). Other settings apps are not rofi menus.
  if [[ ( ${words[0]} == channel.sh || ${words[0]} == windows.sh || ${words[0]} == titlebars.sh || ${words[0]} == notifications.sh ) && $rofi_anchor != center ]]; then
    words+=(--anchor "$rofi_anchor")
  fi
  [[ ${words[0]} == /* || ! -e $here/${words[0]} ]] || words[0]=$here/${words[0]}
  # Keep the rofi backdrop up while the Update channel menu replaces this rofi menu, so the
  # blur and dim do not drop for a moment between the two (#196).
  if [[ ${words[0]##*/} == channel.sh || ${words[0]##*/} == windows.sh || ${words[0]##*/} == titlebars.sh || ${words[0]##*/} == notifications.sh ]]; then
    : > "${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$uid"
  fi
  exec "${words[@]}"
}

# --anchor CORNER (the bar's dA button) opens the hub in that corner; none means centred.
# shellcheck source=core/desktops/shared/hypr/rofi-anchor.sh
source "$here/rofi-anchor.sh"
rofi_anchor_take "$@"
set -- "${rofi_anchor_rest[@]}"

case ${1:-hub} in
  list)   list_apps; exit ;;
  launch)
    # Started by the app drawer through the desktop entry: the drawer left its corner in
    # DEMIARCH_ROFI_ANCHOR (#167).
    if [[ $rofi_anchor == center && -n ${DEMIARCH_ROFI_ANCHOR:-} ]]; then
      rofi_anchor_take --anchor "$DEMIARCH_ROFI_ANCHOR"
    fi
    launch_app "${2:-}"; exit ;;
  hub)    ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) echo "settings.sh: unknown option $1 (hub, list, launch ID)" >&2; exit 1 ;;
esac

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if "$here/launcher.sh" running "-dmenu -p Settings"; then
  pkill -u "$uid" -x rofi 2>/dev/null
  exit 0
fi
# An open app drawer or power menu (rofi) is replaced by the Settings Hub.
pkill -u "$uid" -x rofi 2>/dev/null
exec 9>&-

"$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)
rofi_anchor_theme

# One row per app: the name, shown with its icon (rofi's dmenu icon protocol).
declare -a ids=()
rows=()
while IFS=$'\t' read -r id name comment icon keywords; do
  [[ -n $id ]] || continue
  ids+=("$id")
  # The description follows the name; the keywords are searchable but not shown (meta).
  label=$name
  [[ -z $comment ]] || label="$name   $comment"
  keywords=${keywords//;/,}
  keywords=${keywords//\\/}
  rows+=("$label\0icon\x1f${icon:-applications-system}\x1fmeta\x1f$keywords")
done < <(list_apps)

(( ${#ids[@]} )) || { notify "No settings apps are registered"; exit 0; }

lines=${#ids[@]}
(( lines > 8 )) && lines=8
# -format i gives the row number, so names never have to be matched back. The window is the
# hub's own box (420px wide, sized to the rows), as on the power menu, so a click outside it
# closes the hub (#29).
index=$(printf '%b\n' "${rows[@]}" \
  | rofi -dmenu -i -no-custom -show-icons -format i -p Settings \
      "${rofi_anchor_args[@]}" \
      -theme-str "window { width: 420px; height: 0px; } listview { lines: $lines; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: \"Search settings\"; }" "${rofi_anchor_late_args[@]}") || exit 0

[[ $index =~ ^[0-9]+$ && $index -lt ${#ids[@]} ]] || exit 0
launch_app "${ids[$index]}"
