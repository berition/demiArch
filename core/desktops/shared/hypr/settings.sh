#!/usr/bin/env bash
# Settings (the dA button in the top-left panel; demiArch #34, #661). One centered window
# with a sidebar of categories; typing in its search field finds settings across all pages.
#
#   settings.sh                    the Settings window (same as "settings.sh window")
#   settings.sh window [ID] [--setting KEY]
#                                  the Settings window, optionally on the page for ID
#                                  or on one setting
#   settings.sh list               the registered settings apps, one per line:
#                                  ID<TAB>NAME<TAB>COMMENT<TAB>ICON<TAB>KEYWORDS
#   settings.sh launch ID [--setting KEY]
#                                  open the page for a registered settings app.
#                                  "launch update" opens the updater, "launch keys" the cheatsheet
#   settings.sh hub                same as "settings.sh window"
#   settings.sh --anchor CORNER    same as "settings.sh window" (older command; CORNER is ignored)
#   settings.sh --corner CORNER    alias for --anchor
#   settings.sh --dry-run [--json] show the list of registered settings apps without opening a window
#   settings.sh status [--json]    show active menu state and last action
#   settings.sh last [--json]      show the last recorded menu action
#
# The registry is the folder settings-apps/ next to this script's folder in the toolbox
# (core/desktops/shared/settings-apps/): one freedesktop .desktop file per settings app,
# demiarch-ID.desktop. The same files are linked into ~/.local/share/applications by
# "demiarch converge" (demiArch #33). The main app launcher leaves out every entry this
# registry lists and shows one Settings entry instead. These settings are opened from the
# Settings window (Super+Ctrl+Space).
# Their Exec line calls "settings.sh launch ID", which opens the matching page.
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
menu_py=$here/demiarch_menu.py

# shellcheck source-path=SCRIPTDIR
# shellcheck source=menu-helper.sh
. "$here/menu-helper.sh"

# notify MESSAGE [URGENCY]: normal urgency unless the caller passes critical (errors, #417).
notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u "${2:-normal}" "Settings" "$1" 2>/dev/null; return 0; }

# parse_desktop_entry FILE: parse the [Desktop Entry] group in pure bash (zero subprocess forks).
# Populates _de_type, _de_hidden, _de_action, _de_order, _de_name, _de_comment, _de_icon, _de_keywords.
parse_desktop_entry() {
  local file=$1 line trimmed inside=0 key val
  _de_type="" _de_hidden="" _de_action="" _de_order=""
  _de_name="" _de_comment="" _de_icon="" _de_keywords=""
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    line=${line#"${line%%[![:space:]]*}"}
    if [[ $line == \[* ]]; then
      trimmed=${line%"${line##*[![:space:]]}"}
      if [[ $trimmed == "[Desktop Entry]" ]]; then
        inside=1
      else
        (( inside )) && break
        inside=0
      fi
      continue
    fi
    (( inside )) || continue
    [[ $line == *=* ]] || continue
    key=${line%%=*}
    val=${line#*=}
    key=${key%"${key##*[![:space:]]}"}
    val=${val#"${val%%[![:space:]]*}"}
    case $key in
      Type)              [[ -z $_de_type ]]     && _de_type=$val ;;
      Hidden)            [[ -z $_de_hidden ]]   && _de_hidden=$val ;;
      X-demiArch-Action) [[ -z $_de_action ]]   && _de_action=$val ;;
      X-demiArch-Order)  [[ -z $_de_order ]]    && _de_order=$val ;;
      Name)              [[ -z $_de_name ]]     && _de_name=$val ;;
      Comment)           [[ -z $_de_comment ]]  && _de_comment=$val ;;
      Icon)              [[ -z $_de_icon ]]     && _de_icon=$val ;;
      Keywords)          [[ -z $_de_keywords ]] && _de_keywords=$val ;;
    esac
  done < "$file"
}

registry_file() { printf '%s/demiarch-%s.desktop' "$registry" "$1"; }

list_apps() {
  local file base id order
  for file in "$registry"/demiarch-*.desktop; do
    [[ -f $file ]] || continue
    parse_desktop_entry "$file"
    [[ $_de_type == Application ]] || continue
    [[ $_de_hidden == true ]] && continue
    [[ -n $_de_action ]] || continue
    base=${file##*/}
    id=${base#demiarch-}
    id=${id%.desktop}
    order=$_de_order
    [[ $order =~ ^[0-9]+$ ]] || order=9999
    printf '%05d\t%s\t%s\t%s\t%s\t%s\n' \
      "$order" "$_de_name" "$id" "$_de_comment" "$_de_icon" "$_de_keywords"
  done | LC_ALL=C sort -t$'\t' -k1,1n -k2,2 | while IFS=$'\t' read -r _order name id comment icon keywords; do
    printf '%s\t%s\t%s\t%s\t%s\n' "$id" "$name" "$comment" "$icon" "$keywords"
  done
}

# open_settings_window [ARGS...]: open the combined Settings window, centred.
open_settings_window() {
  window_py=$here/settings-window.py
  if command -v python3 >/dev/null && [[ -f $window_py ]]; then
    unset DEMIARCH_ROFI_ANCHOR
    exec python3 "$window_py" "$@"
  fi
  echo "settings.sh: python3 or settings-window.py is missing, so the Settings window cannot open" >&2
  notify "The Settings window cannot open" critical
  exit 1
}

# launch_app ID [--setting KEY]: open the settings app ID.
launch_app() {
  local id=${1:-} file action
  [[ $id =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo "settings.sh: not a settings app id: $id" >&2; return 1; }
  file=$(registry_file "$id")
  [[ -f $file ]] || { echo "settings.sh: there is no settings app called $id" >&2; notify "There is no settings app called $id" critical; return 1; }
  parse_desktop_entry "$file"
  action=$_de_action

  # Registered panels open on their page of the combined Settings window (#661).
  # The updater and the cheatsheet keep their own windows; custom registry entries run
  # their own action below.
  if [[ -n $action ]]; then
    case $id in
      apps|assistant|bar|bluetooth|cursor|display-settings|hyprland|keyboard|ly-settings|network-manager|notifications|screensaver|sound|startup|wallpaper-manager|windows)
        shift
        open_settings_window "$id" "$@"
        ;;
    esac
  fi

  case $action in
    keys) local sheet=$invoked/cheatsheet.txt
          [[ -f $sheet ]] || sheet=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/cheatsheet.txt
          [[ ! -f $here/app-open.sh ]] || exec "$here/app-open.sh" terminal --class=org.demiarch.float -e less "$sheet"
          exec ghostty --class=org.demiarch.float -e less "$sheet" ;;
    "")   echo "settings.sh: $id has no X-demiArch-Action" >&2; return 1 ;;
  esac
  local -a words
  read -ra words <<< "$action"
  # Main Settings Hub entries open as full centered GTK3 windows (#326), never corner popups.
  unset DEMIARCH_ROFI_ANCHOR
  [[ ${words[0]} == /* || ! -e $here/${words[0]} ]] || words[0]=$here/${words[0]}
  exec "${words[@]}"
}

# Parse --anchor / --corner, --dry-run, --json while preserving positional subcommands.
menu_anchor=center
dry_run=0
as_json=0
declare -a rest=()
while (( $# )); do
  case $1 in
    --anchor|--corner)
      menu_anchor=${2:-center}; shift 2 2>/dev/null || shift $# ;;
    --anchor=*|--corner=*)
      menu_anchor=${1#*=}; shift ;;
    --dry-run)
      dry_run=1; shift ;;
    --json)
      as_json=1; shift ;;
    *)
      rest+=("$1"); shift ;;
  esac
done
set -- "${rest[@]}"

case ${1:-hub} in
  list)   list_apps; exit ;;
  launch)
    shift
    launch_app "$@"; exit ;;
  status)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu status "${extra[@]}"; exit $? ;;
  last)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu last "${extra[@]}"; exit $? ;;
  window)
    shift
    open_settings_window "$@" ;;
  hub)
    if (( ! dry_run )); then
      open_settings_window
    fi ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) echo "settings.sh: unknown option $1 (hub, list, launch ID, window [ID], status, last)" >&2; exit 1 ;;
esac

declare -a ids=() rows=()
while IFS=$'\t' read -r id name comment icon keywords; do
  [[ -n $id ]] || continue
  ids+=("$id")
  keywords=${keywords//;/ }
  rows+=("$id"$'\t'"$name"$'\t'"$comment"$'\t'"${icon:-applications-system}"$'\t'"$keywords")
done < <(list_apps)

(( ${#ids[@]} )) || { notify "No settings apps are registered" critical; exit 0; }

args=(run --menu-id settings --title Settings --anchor "$menu_anchor" --width 420 --search --placeholder "Search settings" --output id --stdin-format tsv)
(( dry_run )) && args+=(--dry-run)
(( as_json )) && args+=(--json)

if (( dry_run )); then
  printf '%s\n' "${rows[@]}" | run_menu "${args[@]}"
  exit $?
fi

pick=$(printf '%s\n' "${rows[@]}" | run_menu "${args[@]}") || exit 0
[[ -n $pick ]] || exit 0
launch_app "$pick"
