#!/usr/bin/env bash
# The power menu: the bar's power button and Super+Escape. It is a toggle: when it is open,
# the same button or key closes it, so power menus never stack. An open app drawer or other
# menu is replaced by the power menu. Built on native GTK3 + gtk-layer-shell (demiarch_menu.py).
#
#   power.sh                       the power menu, centred (Super+Escape)
#   power.sh --anchor northeast    the power menu flush in that screen corner (the bar's power button)
#   power.sh --corner top-right    alias for --anchor northeast
#   power.sh --dry-run [--json]    validate menu spec and placement without opening a window
#   power.sh status [--json]       show active menu state and last action
#   power.sh last [--json]         show the last recorded menu action
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
menu_py=$here/demiarch_menu.py

run_menu() {
  if [[ -n ${DEMIARCH_MENU_BIN:-} ]]; then
    "$DEMIARCH_MENU_BIN" "$@"
  else
    python3 "$menu_py" "$@"
  fi
}

anchor=center
dry_run=0
as_json=0
subcmd=menu
while (( $# )); do
  case $1 in
    --anchor|--corner)
      anchor=${2:-center}; shift 2 2>/dev/null || shift $# ;;
    --anchor=*|--corner=*)
      anchor=${1#*=}; shift ;;
    --dry-run)
      dry_run=1; shift ;;
    --json)
      as_json=1; shift ;;
    status|last|menu)
      subcmd=$1; shift ;;
    -h|--help)
      sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
    *)
      shift ;;
  esac
done

case $subcmd in
  status)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu status "${extra[@]}"; exit $? ;;
  last)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu last "${extra[@]}"; exit $? ;;
esac

# Build JSON spec for the five power actions with icons and destructive/accent styling.
spec='[
  {"id": "Lock",      "label": "Lock",      "icon": "system-lock-screen"},
  {"id": "Log out",   "label": "Log out",   "icon": "system-log-out"},
  {"id": "Restart",   "label": "Restart",   "icon": "system-reboot",   "style": "accent",      "separator_before": true},
  {"id": "Shut down", "label": "Shut down", "icon": "system-shutdown", "style": "destructive"},
  {"id": "Sleep",     "label": "Sleep",     "icon": "system-suspend"}
]'

args=(run --menu-id power --title Power --anchor "$anchor" --width 260 --no-search --output id --stdin-format json)
(( dry_run )) && args+=(--dry-run)
(( as_json )) && args+=(--json)

if (( dry_run )); then
  printf '%s\n' "$spec" | run_menu "${args[@]}"
  exit $?
fi

choice=$(printf '%s\n' "$spec" | run_menu "${args[@]}") || exit 0
[[ -n $choice ]] || exit 0

case $choice in
  "Lock")      loginctl lock-session ;;
  "Log out")   hyprctl dispatch 'hl.dsp.exit()' ;;
  "Restart")   systemctl reboot ;;
  "Shut down") systemctl poweroff ;;
  "Sleep")     systemctl suspend ;;
esac
