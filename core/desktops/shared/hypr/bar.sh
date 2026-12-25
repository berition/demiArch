#!/usr/bin/env bash
# Start, show, hide, toggle or restart the Waybar bar. Super+Shift+B toggles it.
#
#   bar.sh start    start the bar (hidden if ~/.config/hypr/bar.hide exists)
#   bar.sh toggle   hide or show the bar, starting it if needed
#   bar.sh show     make sure the bar is visible
#   bar.sh hide     hide the bar
#   bar.sh restart  restart a running bar so rendered config changes take effect
#
# Create the empty file ~/.config/hypr/bar.hide to start with the bar hidden. Waybar hides
# and shows itself on SIGUSR1, so the bar keeps running while it is hidden.
set -euo pipefail

hide_file=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bar.hide
state_file=${XDG_RUNTIME_DIR:-/tmp}/demiarch-bar.hidden

running() { pgrep -x -u "$(id -u)" waybar >/dev/null; }

workspace_count() {
  local cfg=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/startup.json n=""
  if [[ -f $cfg ]] && command -v jq >/dev/null 2>&1; then
    n=$(jq -r 'if type == "object" and (.workspace_count | type) == "number" then .workspace_count else empty end' "$cfg" 2>/dev/null || true)
  fi
  if [[ $n =~ ^[0-9]+$ ]] && (( n >= 1 && n <= 10 )); then
    printf '%s' "$n"
  else
    printf '5'
  fi
}

render_workspaces() {
  local src=$1 count=$2 list="" i
  for (( i = 1; i <= count; i++ )); do
    list="${list:+$list, }$i"
  done
  awk -v list="$list" '
    !done {
      needle = "\"*\": [1, 2, 3, 4, 5]"
      pos = index($0, needle)
      if (pos) {
        $0 = substr($0, 1, pos - 1) "\"*\": [" list "]" substr($0, pos + length(needle))
        done = 1
      }
    }
    { print }
  ' "$src"
}

start() {
  command -v waybar >/dev/null || { echo "waybar is not installed" >&2; return 1; }
  running && return 0
  # style.css imports the wallpaper colors; without the file Waybar would refuse the style.
  local colors=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/colors.css default
  default=$(dirname "$(readlink -f "${XDG_CONFIG_HOME:-$HOME/.config}/waybar/style.css")")/colors.css
  [[ -e $colors || ! -f $default ]] || cp "$default" "$colors"
  rm -f "$state_file"
  # clock-locale.sh passes the config through since #282 (the clock cards are fixed English
  # and 24 hour), and persistent workspaces follow Startup settings
  # (#162): start Waybar with a copy of its config rendered fresh on every start. Without the
  # helper and at the default 5 workspaces, Waybar starts with its own config as before.
  local config=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/config.jsonc
  local helper=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/clock-locale.sh
  local rendered=${XDG_RUNTIME_DIR:-/tmp}/demiarch-waybar-config.jsonc
  local ws_count have_rendered=0
  ws_count=$(workspace_count)
  local -a options=()
  if [[ -x $helper && -f $config ]] && "$helper" render "$config" > "$rendered.tmp" 2>/dev/null &&
      [[ -s $rendered.tmp ]]; then
    have_rendered=1
  else
    rm -f "$rendered.tmp"
  fi
  if (( ws_count != 5 )) && [[ -f $config ]]; then
    local ws_src=$config
    (( have_rendered )) && ws_src=$rendered.tmp
    if render_workspaces "$ws_src" "$ws_count" > "$rendered.ws" 2>/dev/null && [[ -s $rendered.ws ]]; then
      mv -f "$rendered.ws" "$rendered.tmp"
      have_rendered=1
    else
      rm -f "$rendered.ws"
    fi
  fi
  if (( have_rendered )); then
    mv -f "$rendered.tmp" "$rendered"
    # The style is looked up next to the config, so name it explicitly.
    options=(-c "$rendered" -s "${XDG_CONFIG_HOME:-$HOME/.config}/waybar/style.css")
  fi
  waybar "${options[@]}" >/dev/null 2>&1 &
  disown
}

flip() { pkill -USR1 -x -u "$(id -u)" waybar; }

restart() {
  running || return 0
  local should_hide=0
  if [[ -e $state_file || -e $hide_file ]]; then
    should_hide=1
  fi
  pkill -x -u "$(id -u)" waybar 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    running || break
    sleep 0.1
  done
  start
  if (( should_hide )); then
    sleep 1
    flip && touch "$state_file"
  fi
}

case ${1:-toggle} in
  start)
    start
    if [[ -e $hide_file ]]; then
      sleep 1
      flip && touch "$state_file"
    fi
    ;;
  toggle)
    if ! running; then start; exit 0; fi
    flip
    if [[ -e $state_file ]]; then rm -f "$state_file"; else touch "$state_file"; fi
    ;;
  show)
    if ! running; then start; exit 0; fi
    if [[ -e $state_file ]]; then flip; rm -f "$state_file"; fi
    ;;
  hide)
    running || exit 0
    if [[ ! -e $state_file ]]; then flip; touch "$state_file"; fi
    ;;
  restart)
    restart
    ;;
  *)
    echo "Usage: ${0##*/} {start|toggle|show|hide|restart}" >&2
    exit 1
    ;;
esac
