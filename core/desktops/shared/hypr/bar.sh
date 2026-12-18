#!/usr/bin/env bash
# Start, show, hide or toggle the Waybar bar. Super+Shift+B toggles it.
#
#   bar.sh start    start the bar (hidden if ~/.config/hypr/bar.hide exists)
#   bar.sh toggle   hide or show the bar, starting it if needed
#   bar.sh show     make sure the bar is visible
#   bar.sh hide     hide the bar
#
# Create the empty file ~/.config/hypr/bar.hide to start with the bar hidden. Waybar hides
# and shows itself on SIGUSR1, so the bar keeps running while it is hidden.
set -euo pipefail

hide_file=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bar.hide
state_file=${XDG_RUNTIME_DIR:-/tmp}/demiarch-bar.hidden

running() { pgrep -x -u "$(id -u)" waybar >/dev/null; }

start() {
  command -v waybar >/dev/null || { echo "waybar is not installed" >&2; return 1; }
  running && return 0
  # style.css imports the wallpaper colors; without the file Waybar would refuse the style.
  local colors=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/colors.css default
  default=$(dirname "$(readlink -f "${XDG_CONFIG_HOME:-$HOME/.config}/waybar/style.css")")/colors.css
  [[ -e $colors || ! -f $default ]] || cp "$default" "$colors"
  rm -f "$state_file"
  # The clock follows the user's locale (#49): start Waybar with a copy of its config whose
  # clock format is set for the locale, rendered fresh on every start. Without the helper or
  # when rendering fails, Waybar starts with its own config as before.
  local config=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/config.jsonc
  local helper=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/clock-locale.sh
  local rendered=${XDG_RUNTIME_DIR:-/tmp}/demiarch-waybar-config.jsonc
  local -a options=()
  if [[ -x $helper && -f $config ]] && "$helper" render "$config" > "$rendered.tmp" 2>/dev/null &&
      [[ -s $rendered.tmp ]]; then
    mv -f "$rendered.tmp" "$rendered"
    # The style is looked up next to the config, so name it explicitly.
    options=(-c "$rendered" -s "${XDG_CONFIG_HOME:-$HOME/.config}/waybar/style.css")
  else
    rm -f "$rendered.tmp"
  fi
  waybar "${options[@]}" >/dev/null 2>&1 &
  disown
}

flip() { pkill -USR1 -x -u "$(id -u)" waybar; }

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
  *)
    echo "Usage: ${0##*/} {start|toggle|show|hide}" >&2
    exit 1
    ;;
esac
