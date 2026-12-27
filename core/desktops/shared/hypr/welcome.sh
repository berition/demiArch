#!/usr/bin/env bash
# Welcome notification, once per user (demiArch #398). mode-common.lua runs this at the start of
# every Hyprland session. The first run shows the notification and records it in a persistent
# marker, ~/.local/state/demiarch/welcome-shown ($XDG_STATE_HOME/demiarch when XDG_STATE_HOME is
# set), so later logins stay quiet. The marker survives logouts and reboots; nothing in the
# update or converge steps removes it.
#
# The marker is claimed before the notification is sent, with a hard link that fails when the
# name already exists, so two sessions starting at the same moment show it only once. A marker
# that is a symlink counts as shown and is never written through. When the state directory
# cannot be created or the marker cannot be written, the notification is still shown: a missing
# marker only means it may show again next login.
set -uo pipefail

delay=${DEMIARCH_WELCOME_DELAY:-2}
message='Click Apps or press Super+Space to open programs. Super+/ lists the keys.'

show() {
  sleep "$delay"
  notify-send demiArch "$message"
}

state_home=${XDG_STATE_HOME:-}
[[ -n $state_home ]] || state_home=${HOME:+$HOME/.local/state}
if [[ -z $state_home ]]; then
  show
  exit 0
fi
state=$state_home/demiarch
marker=$state/welcome-shown

# Already shown (a plain file, or a symlink of any kind, dangling included).
if [[ -e $marker || -L $marker ]]; then
  exit 0
fi

if [[ -L $state ]]; then
  show
  exit 0
fi
mkdir -p -- "$state" 2>/dev/null || true
if [[ -L $state || ! -d $state || ! -O $state ]]; then
  show
  exit 0
fi

tmp=$(mktemp "$state/.welcome-shown.XXXXXX" 2>/dev/null) || { show; exit 0; }
printf 'shown %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" > "$tmp" 2>/dev/null || true
chmod 600 -- "$tmp" 2>/dev/null || true
# ln fails when the marker exists, including a symlink planted in the meantime, and never
# replaces it.
if ! ln -- "$tmp" "$marker" 2>/dev/null; then
  rm -f -- "$tmp"
  # Another session claimed the marker: it shows the notification. If the link failed and
  # there is still no marker, show it here so a failed link does not hide it for good.
  if [[ -e $marker || -L $marker ]]; then
    exit 0
  fi
  show
  exit 0
fi
rm -f -- "$tmp"
show
