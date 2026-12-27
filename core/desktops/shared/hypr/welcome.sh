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
#
# The marker is kept only once notify-send has succeeded. When this run claimed the marker and
# notify-send fails (for example swaync is not up yet), or the session ends with TERM or INT
# during the delay or while notify-send runs, the marker is removed again, so the next login
# shows the welcome notification. Only the marker this run claimed is removed, and never a
# symlink.
set -uo pipefail

delay=${DEMIARCH_WELCOME_DELAY:-2}
message='Click Apps or press Super+Space to open programs. Super+/ lists the keys.'

claimed=0
marker=''
sleep_pid=''
notify_pid=''

# release_marker: remove the marker this run claimed, unless it is gone or a symlink now.
release_marker() {
  (( claimed )) || return 0
  claimed=0
  if [[ -n $marker && ! -L $marker ]]; then
    rm -f -- "$marker"
  fi
}

stop_child() {
  [[ -n $1 ]] || return 0
  kill "$1" 2>/dev/null || true
  wait "$1" 2>/dev/null || true
}

# TERM or INT before notify-send succeeded: stop the child, give the marker back, exit cleanly.
on_signal() {
  trap - TERM INT
  stop_child "$sleep_pid"
  stop_child "$notify_pid"
  release_marker
  exit 0
}
trap on_signal TERM INT

show() {
  sleep "$delay" &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=''
  notify-send demiArch "$message" &
  notify_pid=$!
  local rc=0
  wait "$notify_pid" || rc=$?
  notify_pid=''
  if (( rc != 0 )); then
    release_marker
  fi
  trap - TERM INT
  return 0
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
claimed=1
show
