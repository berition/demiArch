#!/usr/bin/env bash
# The app drawer (native GTK3 + gtk-layer-shell): Super+Space, Super+R and the bar's Apps
# button. It is a toggle: when the drawer is open, the same key or button closes it, so
# drawers never stack. A rofi menu or a native GTK menu (such as the power menu) that is
# open is closed first.
# The lock never waits: a press while another toggle is still deciding does nothing.
#
#   launcher.sh          open the drawer centred, or close it when it is open
#   launcher.sh --anchor southwest
#                        open the drawer anchored to the bottom-left above the 44px bar
#                        (the bar's Apps button). Without --anchor it opens centred.
#   launcher.sh running [ARGS]
#                        exit 0 when a launcher of this account (the GTK app drawer or a
#                        rofi menu started with ARGS) is open (power.sh / updates.sh use this)
set -uo pipefail

uid=$(id -u)
here=$(dirname "$(readlink -f "$0")")
pidfile="${XDG_RUNTIME_DIR:-/tmp}/demiarch-app-launcher.$uid.pid"

anchor=center
rest=()
while (( $# )); do
  case $1 in
    --anchor|--anchor=*)
      if [[ $1 == --anchor ]]; then
        value=${2:-}
        (( $# < 2 )) || shift
      else
        value=${1#--anchor=}
      fi
      case $value in
        center|north|south|east|west|northwest|northeast|southwest|southeast) anchor=$value ;;
        *) echo "${0##*/}: unknown anchor '${value}', opening centred" >&2 ;;
      esac
      ;;
    *) rest+=("$1") ;;
  esac
  shift
done
set -- "${rest[@]}"

running_gtk_launcher() {
  local pid=""
  if [[ -f $pidfile ]]; then
    read -r pid < "$pidfile" || true
    if [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      printf '%s' "$pid"
      return 0
    fi
    rm -f "$pidfile"
  fi
  pid=$(pgrep -u "$uid" -f 'python3? .*[/ ]app-launcher\.py($| )' 2>/dev/null | head -n 1 || true)
  if [[ -n $pid ]]; then
    printf '%s' "$pid"
    return 0
  fi
  return 1
}

close_gtk_launcher() {
  local pid _
  pid=$(running_gtk_launcher) || return 1
  kill "$pid" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.05
  done
  rm -f "$pidfile"
  return 0
}

# running_launcher [ARGS]: a launcher of this account is open; with ARGS, check matching rofi
# command lines (e.g. "-dmenu -p Power", "-dmenu -p Updates") or the GTK app drawer.
running_launcher() {
  local query=${1:-} pid cmd
  if [[ -z $query || $query == "app-launcher" || $query == "-show drun" ]]; then
    if running_gtk_launcher >/dev/null; then
      return 0
    fi
  fi
  for pid in $(pgrep -u "$uid" -x rofi 2>/dev/null || true); do
    cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null) || continue
    [[ -z $query || " $cmd " == *" $query "* ]] && return 0
  done
  return 1
}

close_rofi_menus() { pkill -u "$uid" -x rofi 2>/dev/null || true; }

if [[ ${1:-} == running ]]; then
  shift
  running_launcher "$*"
  exit
fi

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if close_gtk_launcher; then
  exit 0
fi

# Close any open rofi menu (e.g. power menu) before opening the app drawer.
close_rofi_menus
# Close an open native GTK menu (Power, Settings, ...) so the drawer replaces it.
if [[ -f $here/demiarch_menu.py ]] && command -v python3 >/dev/null 2>&1; then
  python3 "$here/demiarch_menu.py" close >/dev/null 2>&1 || true
fi
exec 9>&-

# Apps started from the drawer inherit its corner, so a menu among them opens in the same
# corner (#167).
export DEMIARCH_ROFI_ANCHOR=$anchor
exec python3 "$here/app-launcher.py" --anchor "$anchor"
