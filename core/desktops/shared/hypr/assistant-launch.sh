#!/usr/bin/env bash
# Shared launcher for the assistant keybind, app launcher, Settings Hub and CLI.
set -uo pipefail

here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")

notify_off() {
  local answer
  answer=$(notify-send -a demiArch -u normal --wait -A turn-on="Turn on" -- \
    "Local assistant is off" "Open Apps to turn on the local AI assistant." </dev/null 2>/dev/null) || return 0
  if [[ $answer == turn-on ]]; then
    exec "$here/apps.sh" --focus assistant
  fi
  return 0
}

if [[ ${1:-} == --notify-off ]]; then
  notify_off
  exit 0
fi

flag=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/local-assistant
if [[ -f $flag ]]; then
  exec python3 -B "$here/assistant.py"
fi

echo "The local assistant is off. Turn it on from Apps, under Local AI assistant." >&2
if command -v notify-send >/dev/null 2>&1; then
  if command -v setsid >/dev/null 2>&1; then
    setsid -f bash "$here/assistant-launch.sh" --notify-off </dev/null >/dev/null 2>&1 || true
  else
    notify_off </dev/null >/dev/null 2>&1 &
  fi
fi
exit 0
