#!/usr/bin/env bash
# Hyprland config errors as swaync notifications (demiArch #186).
#
# Hyprland's own config error banner sits at the top of the screen, shifts Waybar and resizes
# windows until the error is fixed. hyprland.lua sets debug.suppress_errors so that banner is not
# drawn, and autostart.lua starts "config-errors.sh watch" at login. The watcher reads
# "hyprctl configerrors" once at login and again after every "configreloaded" event on
# Hyprland's event socket (.socket2.sock), and sends any errors to the notification daemon with
# notify-send, so they show as dismissible notifications and stay in the swaync notification
# center.
#
#   config-errors.sh watch   at login: check once, then check after every config reload
#   config-errors.sh check   check once and notify when there are errors
#
# The same errors are not sent again on every reload (matugen and display changes reload the
# config too); they are sent again when they change, or when they come back after being fixed.
# One watcher per session: a second "watch" finds the lock held and exits.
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

runtime=$(_demiarch_runtime_dir) || exit 1
lock=$runtime/demiarch-config-errors.$(id -u).lock
last_file=$runtime/demiarch-config-errors.$(id -u).last
socket_wait=${DEMIARCH_CONFIG_ERRORS_SOCKET_WAIT:-10}

# event_socket: print the path of this session's Hyprland event socket, or return 1.
event_socket() {
  local sig=${HYPRLAND_INSTANCE_SIGNATURE:-} dir inst newest=''
  for dir in "$runtime/hypr" "/tmp/hypr"; do
    if [[ -n $sig && -S $dir/$sig/.socket2.sock ]]; then
      printf '%s\n' "$dir/$sig/.socket2.sock"
      return 0
    fi
  done
  # No signature in the environment: the newest instance that has an event socket.
  for dir in "$runtime/hypr" "/tmp/hypr"; do
    [[ -d $dir ]] || continue
    for inst in "$dir"/*/; do
      inst=${inst%/}
      [[ -S $inst/.socket2.sock ]] || continue
      if [[ -z $newest || $inst -nt $newest ]]; then newest=$inst; fi
    done
  done
  [[ -n $newest ]] || return 1
  printf '%s\n' "$newest/.socket2.sock"
}

# escape TEXT: notification bodies are markup; keep "<", ">" and "&" literal.
escape() {
  local text=$1
  # Quoted replacements: bash 5.2 would otherwise read "&" in them as the matched text.
  local amp='&amp;' lt='&lt;' gt='&gt;'
  text=${text//&/"$amp"}
  text=${text//</"$lt"}
  text=${text//>/"$gt"}
  printf '%s' "$text"
}

# notify BODY: send to the notification daemon, giving swaync a few seconds to come up at login.
# Critical urgency (#417): swaync shows the error in red text and keeps it until it is dismissed.
notify() {
  local body=$1 i
  command -v notify-send >/dev/null || return 0
  for (( i = 0; i < 10; i++ )); do
    if timeout 5 notify-send -a demiArch -u critical -- "Hyprland config error" "$(escape "$body")" \
        >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 0
}

# check: read the current config errors and notify when there are new ones.
check() {
  local errors
  command -v hyprctl >/dev/null || return 0
  errors=$(timeout 5 hyprctl configerrors 2>/dev/null) || return 0
  # Trim blank lines at both ends.
  errors=$(printf '%s\n' "$errors" | sed -e '/[^[:space:]]/,$!d' | sed -e :a -e '/^[[:space:]]*$/{$d;N;ba' -e '}')
  if [[ -z $errors || ${errors,,} == "no errors" || ${errors,,} == "no errors." ]]; then
    rm -f "$last_file"
    return 0
  fi
  if [[ -f $last_file && $(cat "$last_file") == "$errors" ]]; then
    return 0
  fi
  printf '%s' "$errors" > "$last_file" 2>/dev/null
  notify "$errors"
}

# events SOCKET: print each line Hyprland writes to its event socket until it closes.
events() {
  exec python3 -c '
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(sys.argv[1])
with s.makefile("r", encoding="utf-8", errors="replace") as f:
    for line in f:
        sys.stdout.write(line)
        sys.stdout.flush()
' "$1"
}

watch() {
  local sock='' waited=0 line reader_pid=''
  command -v python3 >/dev/null || exit 0
  exec 9>"$lock" || exit 0
  flock -n 9 || exit 0
  rm -f "$last_file"
  until sock=$(event_socket); do
    (( waited < socket_wait )) || exit 0
    sleep 1
    waited=$(( waited + 1 ))
  done
  # Listen before the first check, so a reload during the check is not missed.
  # The reader does not inherit the lock (fd 9). Otherwise, when the watcher is stopped, the
  # reader keeps running with the lock held, and every new "config-errors.sh watch" exits at
  # once because the lock is taken.
  coproc reader { events "$sock"; } 9>&-
  # shellcheck disable=SC2154  # reader_PID is set by coproc reader
  reader_pid=${reader_PID:-}
  trap '[[ -z ${reader_pid:-} ]] || kill "$reader_pid" 2>/dev/null || true' EXIT
  trap 'exit 0' TERM HUP INT
  check
  while IFS= read -r line <&"${reader[0]}"; do
    [[ $line == configreloaded* ]] && check
  done
  exit 0
}

case ${1:-watch} in
  watch) watch ;;
  check) check ;;
  *) echo "usage: config-errors.sh [watch|check]" >&2; exit 2 ;;
esac
