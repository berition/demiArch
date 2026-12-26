#!/usr/bin/env bash
# Toggle helper for the bottom-right bar panels (demiArch #122). Sourced by the Network,
# Sound and Bluetooth launchers, never run on its own.
#
# A panel opened with --anchor from a Waybar button is a toggle: pressing the same button
# again closes it. Opening a different bar panel replaces the one that is already up.
# Launchers without --anchor (Settings Hub, app launcher, Super+Alt+A) skip this and open a
# normal floating window.
#
# The running panel writes "$XDG_RUNTIME_DIR/demiarch-bar-panel.$UID" as "APP PID".

bar_panel_pidfile() {
  printf '%s/demiarch-bar-panel.%s' "${XDG_RUNTIME_DIR:-/tmp}" "$(id -u)"
}

# bar_panel_toggle APP: if APP is already the open bar panel, close it and exit 0.
# If another bar panel is open, close that one and return so APP can start.
bar_panel_toggle() {
  local app=$1 file stored_app stored_pid
  file=$(bar_panel_pidfile)
  [[ -f $file ]] || return 0
  read -r stored_app stored_pid < "$file" || true
  [[ $stored_pid =~ ^[0-9]+$ ]] || { rm -f "$file"; return 0; }
  if ! kill -0 "$stored_pid" 2>/dev/null; then
    rm -f "$file"
    return 0
  fi
  kill "$stored_pid" 2>/dev/null || true
  local _
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$stored_pid" 2>/dev/null || break
    sleep 0.05
  done
  rm -f "$file"
  if [[ $stored_app == "$app" ]]; then
    exit 0
  fi
  return 0
}

# bar_panel_prepare APP ARGS...: when ARGS contain --anchor, apply the toggle.
bar_panel_prepare() {
  local app=$1
  shift
  local arg
  for arg in "$@"; do
    case $arg in
      --anchor|--anchor=*) bar_panel_toggle "$app"; return 0 ;;
    esac
  done
  return 0
}
