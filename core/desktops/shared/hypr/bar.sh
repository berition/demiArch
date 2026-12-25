#!/usr/bin/env bash
# Start, show, hide, toggle, reload, restart, or configure demiarch-bar (demiArch #278).
# Super+Shift+B toggles it.
#
#   bar.sh start            start demiarch-bar (hidden if ~/.config/hypr/bar.hide exists)
#   bar.sh toggle           hide or show the bar, starting it if needed
#   bar.sh show             make sure the bar is visible
#   bar.sh hide             hide the bar
#   bar.sh reload           reload matugen colors & settings in-place (SIGUSR2)
#   bar.sh restart          restart a running bar (fades out and back in)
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
pid_file=${XDG_RUNTIME_DIR:-/tmp}/demiarch-bar/pid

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
  if (( preserve_hidden )); then
    touch "$state_file"
  elif [[ ! -e $hide_file ]]; then
    rm -f "$state_file"
  fi

  local preload=""
  if [[ -f /usr/lib/libgtk-layer-shell.so ]]; then
    preload="/usr/lib/libgtk-layer-shell.so"
  elif [[ -f /usr/lib/libgtk-layer-shell.so.0 ]]; then
    preload="/usr/lib/libgtk-layer-shell.so.0"
  fi

  if [[ -n $preload ]]; then
    LD_PRELOAD="${preload}${LD_PRELOAD:+:$LD_PRELOAD}" python3 "$py" run >/dev/null 2>&1 &
  else
    python3 "$py" run >/dev/null 2>&1 &
  fi
  disown
}

flip() { signal_bar USR1; }

reload_bar() {
  running || return 0
  signal_bar USR2
}

restart() {
  running || return 0
  local should_hide=0
  if [[ -e $state_file || -e $hide_file ]]; then
    should_hide=1
  fi
  signal_bar TERM
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    running || break
    sleep 0.1
  done
  rm -f "$pid_file"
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
