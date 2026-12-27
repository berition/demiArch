#!/usr/bin/env bash
# Vesktop theme sync (#422).
#
# matugen writes the Vesktop theme (midnight-discord, in the wallpaper colors) to
# ~/.local/state/demiarch/vesktop-theme.css instead of straight into Vesktop's themes folder.
# This script copies that staged file to ~/.config/vesktop/themes/midnight-discord.css, except
# while Vesktop runs with no mapped window (closed to the tray). In that state a change inside
# the themes folder makes Vesktop's theme watcher post to a render frame that is gone, which
# shows an error dialog. The staged file then waits until a Vesktop window maps: mode-common.lua
# runs "vesktop-theme.sh open" on window.open for a Vesktop window. The next sync while Vesktop
# is not running, or has a mapped window, also installs it.
#
#   vesktop-theme.sh sync    after matugen: install the staged theme unless Vesktop is tray-only
#   vesktop-theme.sh open    a Vesktop window mapped: install the staged theme
#   vesktop-theme.sh state   print tray-only, mapped or stopped (used by demiArch's Vesktop setup)
#
# A minimized Vesktop window stays mapped in Hyprland, so it counts as mapped. The copy is
# skipped when the installed theme already has the same content, and is written to a temporary
# file in the themes folder and renamed, so Vesktop never reads a half-written theme.
set -uo pipefail

state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
staged=$state/vesktop-theme.css
themes=${XDG_CONFIG_HOME:-$HOME/.config}/vesktop/themes
dest=$themes/midnight-discord.css

# The account whose processes to look at: the owner of HOME when run as root (demiarch update).
account_uid() {
  local uid
  uid=$(id -u)
  if (( uid == 0 )) && [[ -d $HOME ]]; then
    uid=$(stat -c %u "$HOME" 2>/dev/null || printf '%s' "$uid")
  fi
  printf '%s' "$uid"
}

vesktop_running() {
  local uid
  uid=$(account_uid)
  pgrep -u "$uid" -x vesktop >/dev/null 2>&1 && return 0
  pgrep -u "$uid" -x Vesktop >/dev/null 2>&1 && return 0
  pgrep -u "$uid" -x vesktop-bin >/dev/null 2>&1 && return 0
  return 1
}

# vesktop_mapped: Hyprland lists a Vesktop window. "hyprctl clients" leaves out unmapped
# windows, and a window closed to the tray is unmapped, so it is not listed.
vesktop_mapped() {
  local json
  command -v hyprctl >/dev/null 2>&1 || return 1
  command -v jq >/dev/null 2>&1 || return 1
  json=$(hyprctl clients -j 2>/dev/null) || return 1
  jq -e '
    [ .[]?
      | select(
          (((.class // "") | ascii_downcase) == "vesktop")
          or (((.initialClass // "") | ascii_downcase) == "vesktop")
        )
      | select(.mapped != false)
    ] | length > 0
  ' >/dev/null 2>&1 <<< "$json"
}

# vesktop_state: tray-only, mapped or stopped. When Vesktop runs and Hyprland cannot be asked,
# tray-only is assumed, so the themes folder is left alone.
vesktop_state() {
  if ! vesktop_running; then
    printf 'stopped'
  elif vesktop_mapped; then
    printf 'mapped'
  else
    printf 'tray-only'
  fi
}

install_staged() {
  local tmp
  [[ -f $staged ]] || return 0
  if [[ -f $dest && ! -L $dest ]] && cmp -s "$staged" "$dest"; then
    return 0
  fi
  mkdir -p "$themes" || return 1
  tmp=$(mktemp "$themes/.midnight-discord.css.XXXXXX") || return 1
  if ! cat "$staged" > "$tmp"; then
    rm -f "$tmp"
    return 1
  fi
  chmod 644 "$tmp"
  mv -f "$tmp" "$dest" || { rm -f "$tmp"; return 1; }
}

lock_sync() {
  mkdir -p "$state" 2>/dev/null || true
  command -v flock >/dev/null 2>&1 || return 0
  exec 8>"$state/vesktop-theme.lock" || return 0
  flock -w 10 8 || true
}

sync_theme() {
  local force=${1:-0}
  lock_sync
  [[ -f $staged ]] || return 0
  if (( ! force )) && [[ $(vesktop_state) == tray-only ]]; then
    return 0
  fi
  install_staged
}

case ${1:-sync} in
  sync)  sync_theme 0 ;;
  open)  sync_theme 1 ;;
  state) vesktop_state; printf '\n' ;;
  *)     echo "usage: ${0##*/} sync | open | state" >&2; exit 1 ;;
esac
