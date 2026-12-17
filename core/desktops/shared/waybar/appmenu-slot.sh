#!/usr/bin/env bash
# Fast Waybar reader for the top-left global app menu slots (0..7) and fallback window title.
#
#   appmenu-slot.sh 0..7    print slot-N.json when the appmenu daemon is running, else empty
#   appmenu-slot.sh title   print title.json when the daemon is running, else fall back to
#                           hyprctl -j activewindow so the top-left pill always shows the title
set -euo pipefail

dir=${XDG_RUNTIME_DIR:-/tmp}/demiarch-appmenu
pid_file=$dir/daemon.pid
slot=${1:-title}

daemon_alive() {
  local pid
  [[ -r $pid_file ]] || return 1
  read -r pid < "$pid_file" || return 1
  [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

case $slot in
  title)
    if daemon_alive && [[ -r $dir/title.json ]]; then
      cat "$dir/title.json"
      exit 0
    fi
    if [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null && command -v jq >/dev/null; then
      title=$(hyprctl -j activewindow 2>/dev/null | jq -r '.title // empty' 2>/dev/null || true)
      if [[ -n $title ]]; then
        jq -cn --arg t "$title" '{text: ($t | if length > 60 then .[0:59] + "…" else . end), tooltip: $t, class: "active"}'
        exit 0
      fi
    fi
    printf '{"text":"","class":"empty"}\n'
    ;;
  [0-7])
    if daemon_alive && [[ -r $dir/slot-$slot.json ]]; then
      cat "$dir/slot-$slot.json"
    else
      printf '{"text":"","class":"empty"}\n'
    fi
    ;;
  *)
    printf '{"text":"","class":"empty"}\n'
    ;;
esac
