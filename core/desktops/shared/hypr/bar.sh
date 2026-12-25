#!/usr/bin/env bash
# Start, show, hide, toggle, reload, restart, or configure demiarch-bar (demiArch #278).
# Super+Shift+B toggles it.
#
#   bar.sh start            start demiarch-bar (hidden if ~/.config/hypr/bar.hide exists)
#   bar.sh toggle           hide or show the bar, starting it if needed
#   bar.sh show             make sure the bar is visible
#   bar.sh hide             hide the bar
#   bar.sh reload           reload matugen colors & settings in-place (SIGUSR2)
#   bar.sh restart          restart a running bar (fades out and back in); replaces a running
#                           Waybar with demiarch-bar, and starts demiarch-bar when no bar runs
#                           unless the session is hidden
#   bar.sh status [--json]  show current bar state, config, and last action
#   bar.sh last             print the last recorded action
#   bar.sh oled [...]       inspect or toggle OLED pixel-shift mode (off by default)
#   bar.sh get|set|geometry|reset [...]  inspect or change bar settings via CLI
#
# Create the empty file ~/.config/hypr/bar.hide to start with the bar hidden. demiarch-bar
# owns the initial bar.hide check on startup and toggles visibility on SIGUSR1, so the bar
# keeps running while hidden without any post-launch double-toggle.
set -euo pipefail

script_dir=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
hide_file=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bar.hide
state_file=${XDG_RUNTIME_DIR:-/tmp}/demiarch-bar.hidden
runtime_dir=${XDG_RUNTIME_DIR:-/tmp}/demiarch-bar
pid_file=$runtime_dir/pid
log_file=$runtime_dir/bar.log

bar_py() {
  local installed=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/demiarch-bar.py
  if [[ -r $installed ]]; then
    printf '%s' "$installed"
  else
    printf '%s' "$script_dir/demiarch-bar.py"
  fi
}

running() {
  if [[ -r $pid_file ]]; then
    local pid
    read -r pid < "$pid_file" 2>/dev/null || pid=""
    if [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  fi
  pgrep -f -u "$(id -u)" 'demiarch-bar\.py run' >/dev/null 2>&1
}

signal_bar() {
  local sig=$1
  pkill "-$sig" -f -u "$(id -u)" 'demiarch-bar\.py run' 2>/dev/null || true
}

start() {
  local preserve_hidden=${1:-0}
  local py
  py=$(bar_py)
  [[ -r $py ]] || { echo "demiarch-bar.py not found" >&2; return 1; }
  command -v python3 >/dev/null || { echo "python3 is not installed" >&2; return 1; }
  running && return 0

  # Ensure the matugen palette file exists so the bar and panels share colors immediately.
  local colors=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/colors.css default=""
  local style=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/style.css
  if [[ -e $style ]]; then
    default=$(dirname "$(readlink -f "$style")")/colors.css
  fi
  if [[ ! -e $colors && -n $default && -f $default ]]; then
    mkdir -p "$(dirname "$colors")"
    cp "$default" "$colors"
  fi
  mkdir -p "$runtime_dir"
  if (( preserve_hidden )); then
    touch "$state_file"
  elif [[ ! -e $hide_file ]]; then
    # An explicit start comes up visible: drop a stale hidden marker left by an earlier session.
    rm -f "$state_file"
  fi

  # Keep startup output out of the caller's stdout, but record it so a failed start can be read.
  local log=$log_file
  if ! : >> "$log" 2>/dev/null; then
    log=/dev/null
  fi

  local preload=""
  if [[ -f /usr/lib/libgtk-layer-shell.so ]]; then
    preload="/usr/lib/libgtk-layer-shell.so"
  elif [[ -f /usr/lib/libgtk-layer-shell.so.0 ]]; then
    preload="/usr/lib/libgtk-layer-shell.so.0"
  fi

  # Detach from the caller's terminal (new session via setsid, or nohup) with stdin from
  # /dev/null, so the bar survives when the terminal that ran "demiarch update" closes (SIGHUP).
  local -a detach=(nohup)
  if command -v setsid >/dev/null 2>&1; then
    detach=(setsid)
  fi
  if [[ -n $preload ]]; then
    LD_PRELOAD="${preload}${LD_PRELOAD:+:$LD_PRELOAD}" "${detach[@]}" python3 "$py" run </dev/null >>"$log" 2>&1 &
  else
    "${detach[@]}" python3 "$py" run </dev/null >>"$log" 2>&1 &
  fi
  disown
}

flip() { signal_bar USR1; }

reload_bar() {
  running || return 0
  signal_bar USR2
}

waybar_running() {
  pgrep -x -u "$(id -u)" waybar >/dev/null 2>&1
}

stop_waybar() {
  pkill -x -u "$(id -u)" waybar 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    waybar_running || break
    sleep 0.1
  done
  waybar_running && pkill -KILL -x -u "$(id -u)" waybar 2>/dev/null || true
}

stop_bar() {
  signal_bar TERM
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    running || break
    sleep 0.1
  done
  rm -f "$pid_file"
}

# Restart the bar. A session still running Waybar (an upgrade through "demiarch update") has
# Waybar replaced by demiarch-bar. When neither bar is running, start demiarch-bar unless the
# session is explicitly hidden (bar.hide, or the runtime hidden marker).
restart() {
  local bar_was=0 waybar_was=0 should_hide=0
  running && bar_was=1
  waybar_running && waybar_was=1
  if [[ -e $hide_file ]]; then
    should_hide=1
  elif [[ -e $state_file ]] && (( bar_was || ! waybar_was )); then
    # Replacing a visible Waybar ignores a stale runtime hidden marker left by an earlier
    # session; start() clears it. Restarting a hidden demiarch-bar keeps it hidden.
    should_hide=1
  fi
  if (( ! bar_was && ! waybar_was && should_hide )); then
    return 0
  fi
  (( bar_was )) && stop_bar
  (( waybar_was )) && stop_waybar
  start "$should_hide"
}

case ${1:-toggle} in
  start)
    start 0 ;;
  toggle)
    if ! running; then
      start 0
    elif [[ -e $state_file ]]; then
      flip && rm -f "$state_file"
    else
      flip && touch "$state_file"
    fi ;;
  show)
    if ! running; then
      start 0
    elif [[ -e $state_file ]]; then
      flip && rm -f "$state_file"
    fi ;;
  hide)
    if running && [[ ! -e $state_file ]]; then
      flip && touch "$state_file"
    fi ;;
  reload)
    reload_bar ;;
  restart)
    restart ;;
  status|last|get|set|oled|geometry|reset)
    exec python3 "$(bar_py)" "$@" ;;
  *)
    echo "Usage: ${0##*/} start|toggle|show|hide|reload|restart|status|last|get|set|oled|geometry|reset" >&2
    exit 1 ;;
esac
