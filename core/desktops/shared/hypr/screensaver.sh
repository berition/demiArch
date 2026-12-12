#!/usr/bin/env bash
# The screensaver, the way Omarchy does it: the demiArch logo drawn by terminaltexteffects
# (tte) in a fullscreen Ghostty on every screen. hypridle starts it after five minutes; any key,
# or moving focus away, ends it. Nothing locks on idle; locking is manual.
#
#   screensaver.sh start   one Ghostty per screen (does nothing if one is already up)
#   screensaver.sh run     what each Ghostty runs: random tte effects until there is input
#
# The logo is the dA mark, ~/.config/hypr/screensaver.txt (screensaver-small.txt on small
# screens). It fades from the wallpaper's primary color (matugen) into the demiArch cyan.
set -uo pipefail

class=org.demiarch.screensaver
logo=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/screensaver.txt
small=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/screensaver-small.txt
colors=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/matugen/hyprland.lua

start() {
  command -v tte >/dev/null || exit 0
  pgrep -u "$(id -u)" -f -- "--class=$class" >/dev/null && exit 0
  local focused m
  focused=$(hyprctl monitors -j | jq -r '.[] | select(.focused) | .name')
  for m in $(hyprctl monitors -j | jq -r '.[].name'); do
    hyprctl dispatch "hl.dsp.focus({ monitor = \"$m\" })" >/dev/null
    hyprctl dispatch "hl.dsp.exec_cmd(\"ghostty --class=$class --background=#000000 \
--background-opacity=1 --window-padding-x=0 --window-padding-y=0 --cursor-style-blink=false \
--confirm-close-surface=false --gtk-single-instance=false -e $0 run\")" >/dev/null
  done
  hyprctl dispatch "hl.dsp.focus({ monitor = \"$focused\" })" >/dev/null
}

# color NAME DEFAULT: a six-digit hex color from the matugen Hyprland colors, or DEFAULT.
color() {
  local hex
  hex=$(sed -n "s/.*$1 *= *\"rgba(\([0-9a-fA-F]\{6\}\).*/\1/p" "$colors" 2>/dev/null | head -n1)
  printf '%s' "${hex:-$2}"
}

in_focus() { hyprctl activewindow -j 2>/dev/null | jq -e ".class == \"$class\"" >/dev/null; }

stop() {
  hyprctl eval 'hl.config({ cursor = { invisible = false } })' >/dev/null 2>&1
  pkill -u "$(id -u)" -x tte 2>/dev/null
  pkill -u "$(id -u)" -f -- "--class=$class" 2>/dev/null
  exit 0
}

run() {
  local -a effects=(beams binarypath blackhole bouncyballs bubbles burn colorshift crumble
    decrypt errorcorrect expand fireworks matrix middleout orbittingvolley overflow pour
    print rain randomsequence rings scattered slice slide spotlights spray swarm sweep
    unstable vhstape waves wipe)
  local a b effect file=$logo
  a=$(color m_primary b9a8f7) b=4fd8ff   # lavender from the wallpaper colors into demiArch cyan
  trap stop INT TERM HUP QUIT
  # The large logo is 43x24; a very small or very scaled screen gets the 22x12 one.
  (( $(tput cols) < 46 || $(tput lines) < 26 )) && [[ -f $small ]] && file=$small
  hyprctl eval 'hl.config({ cursor = { invisible = true } })' >/dev/null 2>&1
  printf '\e[?25l'
  while true; do
    effect=${effects[RANDOM % ${#effects[@]}]}
    tte -i "$file" --frame-rate 120 --canvas-width 0 --canvas-height $(( $(tput lines) - 2 )) \
      --anchor-canvas c --anchor-text c "$effect" --final-gradient-stops "$a" "$b" \
      --final-gradient-direction horizontal 2>/dev/null &
    while pgrep -u "$(id -u)" -x tte >/dev/null; do
      if read -rsn 1 -t 2 || ! in_focus; then stop; fi
    done
  done
}

case ${1:-start} in
  start) start ;;
  run)   run ;;
  *)     sed -n '2,9p' "$0" >&2; exit 1 ;;
esac
