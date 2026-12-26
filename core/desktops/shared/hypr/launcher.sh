#!/usr/bin/env bash
# The app drawer (native GTK3 + gtk-layer-shell): Super+Space, Super+R and the bar's Apps
# button. A lightweight resident daemon keeps GTK3, gtk-layer-shell, matugen CSS and the
# .desktop index warm in memory so opens feel instantaneous (<50 ms).
# It is a toggle: when the drawer is open, the same key or button closes it, so drawers
# never stack. A rofi menu or a native GTK menu (such as the power menu) that is open is
# closed first.
# The lock never waits: a press while another toggle is still deciding does nothing.
#
#   launcher.sh          open the drawer centred, or close it when it is open
#   launcher.sh --anchor southwest
#                        open the drawer anchored to the bottom-left above the 44px bar
#                        (the bar's Apps button). Without --anchor it opens centred.
#   launcher.sh --daemon pre-warm the background daemon without opening the drawer
#   launcher.sh dismiss  hide an open drawer without stopping the daemon
#   launcher.sh running [ARGS]
#                        exit 0 when a launcher of this account (the GTK app drawer when
#                        actively open, or a rofi menu started with ARGS) is open
set -uo pipefail

_demiarch_runtime_dir() {
  if [[ -n ${XDG_RUNTIME_DIR:-} ]]; then
    printf '%s' "$XDG_RUNTIME_DIR"
    return 0
  fi
  local uid dir meta
  uid=$(id -u)
  dir="/tmp/demiarch-runtime-$uid"
  mkdir -m 700 -- "$dir" 2>/dev/null || true
  if [[ -L $dir || ! -d $dir ]]; then
    printf 'demiarch: unsafe runtime fallback directory %s\n' "$dir" >&2
    return 1
  fi
  meta=$(stat -c '%u %a' -- "$dir" 2>/dev/null) || return 1
  if [[ $meta != "$uid 700" ]]; then
    printf 'demiarch: unsafe runtime fallback directory %s (got %s, want %s 700)\n' "$dir" "$meta" "$uid" >&2
    return 1
  fi
  printf '%s' "$dir"
}

uid=${UID:-$(id -u)}
rt=$(_demiarch_runtime_dir) || exit 1
pidfile="$rt/demiarch-app-launcher.$uid.pid"
daemon_pidfile="$rt/demiarch-app-launcher-daemon.$uid.pid"
daemon_sock="$rt/demiarch-app-launcher.$uid.sock"
cmdfile="$rt/demiarch-app-launcher.$uid.cmd"
reply_fifo=""

cleanup_fifo() {
  if [[ -n $reply_fifo ]]; then
    rm -f "$reply_fifo"
  fi
}
trap cleanup_fifo EXIT

anchor=center
daemon_only=0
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
    --daemon) daemon_only=1 ;;
    *) rest+=("$1") ;;
  esac
  shift
done
set -- "${rest[@]}"

is_app_launcher_pid() {
  local pid=$1 args=() a
  [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null || return 1
  [[ -r /proc/$pid/cmdline ]] || return 1
  mapfile -d '' -t args < "/proc/$pid/cmdline" 2>/dev/null || return 1
  for a in "${args[@]:1}"; do
    [[ ${a##*/} == app-launcher.py ]] && return 0
  done
  return 1
}

running_daemon_pid() {
  local pid=""
  [[ -f $daemon_pidfile ]] || return 1
  read -r pid < "$daemon_pidfile" || true
  if is_app_launcher_pid "$pid" && [[ -S $daemon_sock ]]; then
    printf '%s' "$pid"
    return 0
  fi
  rm -f "$daemon_pidfile"
  return 1
}

# Send a synchronous command to the warm daemon via SIGUSR1 + reply FIFO (0 python forks).
send_daemon_cmd() {
  local dpid=$1 action=$2 target_anchor=${3:-center} reply=""
  reply_fifo="$rt/demiarch-app-launcher-reply.$uid.$$.fifo"
  rm -f "$reply_fifo"
  mkfifo -m 600 "$reply_fifo" 2>/dev/null || return 1
  exec 8<>"$reply_fifo"
  printf '%s %s %s\n' "$action" "$target_anchor" "$reply_fifo" > "$cmdfile"
  if ! kill -USR1 "$dpid" 2>/dev/null; then
    exec 8>&-
    rm -f "$reply_fifo"
    reply_fifo=""
    return 1
  fi
  if read -t 1 -r reply <&8; then
    exec 8>&-
    rm -f "$reply_fifo"
    reply_fifo=""
    [[ $reply == opened || $reply == closed || $reply == ok || $reply == pong ]] && return 0
  else
    exec 8>&-
    rm -f "$reply_fifo"
    reply_fifo=""
  fi
  return 1
}

running_gtk_launcher() {
  local pid="" line
  if [[ -f $pidfile ]]; then
    read -r pid < "$pidfile" || true
    if [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      printf '%s' "$pid"
      return 0
    fi
    rm -f "$pidfile"
  fi
  # When the daemon is running and pidfile is absent, the drawer is hidden (not open).
  if running_daemon_pid >/dev/null; then
    return 1
  fi
  # Fallback for legacy/one-shot non-daemon app-launcher.py processes.
  while IFS= read -r line; do
    [[ -n $line ]] || continue
    [[ $line == *"--daemon"* ]] && continue
    printf '%s' "${line%% *}"
    return 0
  done < <(pgrep -u "$uid" -af 'python3? .*[/ ]app-launcher\.py($| )' 2>/dev/null || true)
  return 1
}

close_oneshot_launcher() {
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

spawn_detached() {
  if command -v setsid >/dev/null 2>&1; then
    setsid -f "$@" </dev/null >/dev/null 2>&1 9>&-
  else
    "$@" </dev/null >/dev/null 2>&1 9>&- &
  fi
}

if [[ ${1:-} == running ]]; then
  shift
  running_launcher "$*"
  exit
fi

if [[ ${1:-} == dismiss || ${1:-} == close ]]; then
  if dpid=$(running_daemon_pid); then
    send_daemon_cmd "$dpid" dismiss center && exit 0
  fi
  close_oneshot_launcher || true
  exit 0
fi

if [[ ${1:-} == reload ]]; then
  if dpid=$(running_daemon_pid); then
    kill -USR2 "$dpid" 2>/dev/null || true
    send_daemon_cmd "$dpid" reload center || true
  fi
  exit 0
fi

exec 9>"$rt/demiarch-launcher.$uid.lock"
flock -n 9 || exit 0

if (( daemon_only )); then
  if running_daemon_pid >/dev/null; then
    exit 0
  fi
  here=$(dirname "$(readlink -f "$0")")
  spawn_detached python3 "$here/app-launcher.py" --daemon
  exit 0
fi

# Warm fast path: signal the resident daemon without spawning python3.
if dpid=$(running_daemon_pid); then
  if send_daemon_cmd "$dpid" toggle "$anchor"; then
    exit 0
  fi
  rm -f "$daemon_pidfile" "$daemon_sock"
fi

# If a legacy/one-shot launcher is open, toggle it closed.
if close_oneshot_launcher; then
  exit 0
fi

# Cold auto-spawn path: close any open rofi or native GTK menu before opening.
here=$(dirname "$(readlink -f "$0")")
close_rofi_menus
if [[ -f "$rt/demiarch-menu-$uid/active.json" && -f $here/demiarch_menu.py ]] \
  && command -v python3 >/dev/null 2>&1; then
  python3 "$here/demiarch_menu.py" close >/dev/null 2>&1 || true
fi

# Apps started from the drawer inherit its corner, so a menu among them opens in the same
# corner (#167).
export DEMIARCH_ROFI_ANCHOR=$anchor

reply_fifo="$rt/demiarch-app-launcher-reply.$uid.$$.fifo"
rm -f "$reply_fifo"
mkfifo -m 600 "$reply_fifo" 2>/dev/null || reply_fifo=""
if [[ -n $reply_fifo ]]; then
  exec 8<>"$reply_fifo"
fi

extra_args=()
[[ -n $reply_fifo ]] && extra_args=(--ready-fifo "$reply_fifo")

if command -v setsid >/dev/null 2>&1; then
  setsid python3 "$here/app-launcher.py" --daemon --open --anchor "$anchor" \
    "${extra_args[@]}" </dev/null >/dev/null 2>&1 9>&- &
else
  python3 "$here/app-launcher.py" --daemon --open --anchor "$anchor" \
    "${extra_args[@]}" </dev/null >/dev/null 2>&1 9>&- &
fi
child_pid=$!
exec 9>&-

if [[ -n $reply_fifo ]]; then
  reply=""
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
    if read -t 0.1 -r reply <&8; then
      break
    fi
    kill -0 "$child_pid" 2>/dev/null || break
  done
  exec 8>&-
  rm -f "$reply_fifo"
  reply_fifo=""
fi
exit 0
