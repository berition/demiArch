#!/usr/bin/env bash
# Clicks on a window in the bottom centre panel, where each workspace (1 to 5) holds its own
# inline taskbar (hyprland/workspaces with workspace-taskbar). Waybar calls:
#
#   taskbar.sh ADDRESS BUTTON
#
#   BUTTON 1  left: focus the window (and switch to its workspace) and raise it to the top.
#             Clicking the focused window
#             minimizes it. Clicking a minimized window restores it. Focusing from the taskbar
#             leaves the cursor where it is; Super+H/J/K/L still warps the cursor to the focused
#             window.
#   BUTTON 2  middle: close the window
#   BUTTON 3  right: minimize the window, or bring it back when it is minimized
#
# Minimize and restore go through ~/.config/hypr/minimize.sh, shared with the title bar buttons
# and the hyprbars minimize button. A minimized window stays on its own workspace, tagged
# "demiarch-minimized" (or "demiarch-revealed" while show-desktop shows it); windows left on
# special:minimized by an older config count as minimized too.
set -uo pipefail

address=${1:-}
button=${2:-1}
[[ $address =~ ^0x[0-9a-fA-F]+$ ]] || exit 1
command -v hyprctl >/dev/null || exit 0

minimize_sh=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/minimize.sh

dispatch() { hyprctl dispatch "$1" >/dev/null 2>&1 || true; }

# Hyprland warps the cursor to a window when hl.dsp.focus runs, unless cursor.no_warps is
# set. Tiling leaves warps on so Super+H/J/K/L still move the cursor; Floating turns warps
# off. Saving the pointer and putting it back after the click keeps the taskbar from
# jumping the cursor in either mode, without changing those key binds.
#
# Only the immediate actions (focus and close) are wrapped here. Minimize and restore wait
# for the magic-lamp animation, so saving the pointer before that animation and putting it
# back afterwards would snap it to the click and discard any movement made while the
# animation played (#539). Those calls pass --keep-cursor instead, and minimize.sh saves
# and restores the pointer right around its own focus dispatch, after the animation.
cursor_x=''
cursor_y=''
save_cursor() {
  local pos
  pos=$(hyprctl -j cursorpos 2>/dev/null) || return 0
  cursor_x=$(jq -r '.x // empty' <<< "$pos" 2>/dev/null)
  cursor_y=$(jq -r '.y // empty' <<< "$pos" 2>/dev/null)
  [[ $cursor_x =~ ^-?[0-9]+([.][0-9]+)?$ && $cursor_y =~ ^-?[0-9]+([.][0-9]+)?$ ]] || {
    cursor_x=''
    cursor_y=''
  }
}
restore_cursor() {
  [[ -n $cursor_x && -n $cursor_y ]] || return 0
  dispatch "hl.dsp.cursor.move({ x = $cursor_x, y = $cursor_y })"
}

clients=$(hyprctl clients -j 2>/dev/null) || exit 0
workspace=$(jq -r --arg a "$address" '.[] | select(.address == $a) | .workspace.name' <<< "$clients")
[[ -n $workspace ]] || exit 0
tags=$(jq -r --arg a "$address" \
  '.[] | select(.address == $a) | [(.tags // [])[] | sub("\\*$"; "")] | join(" ")' <<< "$clients")
active=$(hyprctl activewindow -j 2>/dev/null | jq -r '.address // empty')
sel="window = \"address:$address\""

focus() { dispatch "hl.dsp.focus({ $sel })"; }
# Focusing does not change the stacking order, so a floating window behind others stayed
# behind after a taskbar click (#702). Raise it the same way Alt+Tab and Super+H/J/K/L do
# (#197): hl.dsp.window.alter_zorder top, which Hyprland 0.57 accepts for a window selector.
raise() { dispatch "hl.dsp.window.alter_zorder({ mode = \"top\", $sel })"; }

minimized() {
  [[ $workspace == special:minimized || " $tags " == *" demiarch-minimized "* ||
     " $tags " == *" demiarch-revealed "* ]]
}

minimize() { "$minimize_sh" --keep-cursor minimize "$address"; }
restore() { "$minimize_sh" --keep-cursor restore "$address"; }

toggle_minimize() {
  if minimized; then restore
  else minimize
  fi
}

case $button in
  2)
    save_cursor
    dispatch "hl.dsp.window.close({ $sel })"
    restore_cursor ;;
  3) toggle_minimize ;;
  *)
    if minimized; then
      restore
    elif [[ $active == "$address" ]]; then
      toggle_minimize
    else
      save_cursor
      focus
      raise
      restore_cursor
    fi ;;
esac
