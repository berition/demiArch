#!/usr/bin/env bash
# Clicks on a window in the bottom centre panel, where each workspace (1 to 5) holds its own
# inline taskbar (hyprland/workspaces with workspace-taskbar). Waybar calls:
#
#   taskbar.sh ADDRESS BUTTON
#
#   BUTTON 1  left: focus the window (and switch to its workspace). Clicking the focused window
#             minimizes it in Standard mode, like the old taskbar's activate. Clicking a
#             minimized window restores it.
#   BUTTON 2  middle: close the window
#   BUTTON 3  right: minimize the window, or bring it back when it is minimized (Standard mode)
#
# Minimize and restore go through ~/.config/hypr/minimize.sh, shared with Super+Down, Super+D
# and the hyprbars minimize button. A minimized window stays on its own workspace, tagged
# "demiarch-minimized" (or "demiarch-revealed" while Super+D shows it); windows left on
# special:minimized by an older config count as minimized too. In Tiling mode a right-click, or
# a click on the focused window, only focuses the window.
set -uo pipefail

address=${1:-}
button=${2:-1}
[[ $address =~ ^0x[0-9a-fA-F]+$ ]] || exit 1
command -v hyprctl >/dev/null || exit 0

state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
minimize_sh=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/minimize.sh

# current_mode: the saved choice, else the mode this install started with.
current_mode() {
  local saved=''
  [[ -r $state/desktop-mode ]] && saved=$(head -n 1 "$state/desktop-mode" | tr -d '[:space:]')
  case $saved in
    standard|tiling) echo "$saved"; return ;;
  esac
  case $(readlink "${XDG_CONFIG_HOME:-$HOME/.config}/hypr/mode.lua" 2>/dev/null) in
    */desktops/tiling/*|*/desktops/native/*) echo tiling ;;
    *)                                      echo standard ;;
  esac
}

dispatch() { hyprctl dispatch "$1" >/dev/null 2>&1 || true; }

clients=$(hyprctl clients -j 2>/dev/null) || exit 0
workspace=$(jq -r --arg a "$address" '.[] | select(.address == $a) | .workspace.name' <<< "$clients")
[[ -n $workspace ]] || exit 0
tags=$(jq -r --arg a "$address" \
  '.[] | select(.address == $a) | [(.tags // [])[] | sub("\\*$"; "")] | join(" ")' <<< "$clients")
active=$(hyprctl activewindow -j 2>/dev/null | jq -r '.address // empty')
sel="window = \"address:$address\""

focus() { dispatch "hl.dsp.focus({ $sel })"; }

minimized() {
  [[ $workspace == special:minimized || " $tags " == *" demiarch-minimized "* ||
     " $tags " == *" demiarch-revealed "* ]]
}

minimize() { "$minimize_sh" minimize "$address"; }
restore() { "$minimize_sh" restore "$address"; }

toggle_minimize() {
  if minimized; then restore
  elif [[ $(current_mode) != standard ]]; then focus
  else minimize
  fi
}

case $button in
  2) dispatch "hl.dsp.window.close({ $sel })" ;;
  3) toggle_minimize ;;
  *)
    if minimized; then
      restore
    elif [[ $active == "$address" ]]; then
      toggle_minimize
    else
      focus
    fi ;;
esac
