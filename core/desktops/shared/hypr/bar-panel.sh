#!/usr/bin/env bash
# Toggle helper for the bottom-right bar panels (demiArch #122). Sourced by the Network,
# Sound and Bluetooth launchers, never run on its own.
#
# A panel opened with --anchor from a Waybar button is a toggle: pressing the same button
# again closes it. Opening a different bar panel replaces the one that is already up.
# Launchers without --anchor (Settings Hub, app launcher, Super+Alt+A) skip this and open a
# normal floating window.
#
# The running panel writes "$XDG_RUNTIME_DIR/demiarch-bar-panel.$UID" as "APP PID TOKEN".

_demiarch_runtime_dir() {
  if [[ -n ${XDG_RUNTIME_DIR:-} ]]; then
    printf '%s' "$XDG_RUNTIME_DIR"
    return 0
  fi
  local uid dir meta
  uid=$(id -u)
  dir="/tmp/demiarch-runtime-$uid"
  mkdir -m 700 -- "$dir" 2>/dev/null || true
  if [[ -L $dir || ! -d $dir ]]; then
    printf 'demiarch: unsafe runtime fallback directory %s\n' "$dir" >&2
    return 1
  fi
  meta=$(stat -c '%u %a' -- "$dir" 2>/dev/null) || return 1
  if [[ $meta != "$uid 700" ]]; then
    printf 'demiarch: unsafe runtime fallback directory %s (got %s, want %s 700)\n' "$dir" "$meta" "$uid" >&2
    return 1
  fi
  printf '%s' "$dir"
}

bar_panel_pidfile() {
  local rt
  rt=$(_demiarch_runtime_dir) || return 1
  printf '%s/demiarch-bar-panel.%s' "$rt" "$(id -u)"
}

bar_panel_closed_file() {
  local rt
  rt=$(_demiarch_runtime_dir) || return 1
  printf '%s/demiarch-bar-panel.closed.%s' "$rt" "$(id -u)"
}

bar_panel_lockfile() {
  local rt
  rt=$(_demiarch_runtime_dir) || return 1
  printf '%s/demiarch-bar-panel.%s.lock' "$rt" "$(id -u)"
}

_bar_panel_debug_log() {
  local rt
  rt=$(_demiarch_runtime_dir 2>/dev/null) || return 0
  if [[ ${DEMIARCH_POPUP_DEBUG:-} != 1 && ! -e "$rt/demiarch-popup-debug" ]]; then
    return 0
  fi
  local ts
  ts=$(date '+%Y-%m-%d %H:%M:%S.%3N' 2>/dev/null || date '+%Y-%m-%d %H:%M:%S')
  printf '%s pid=%s [bar-panel.sh] %s\n' "$ts" "$$" "$*" >> "$rt/demiarch-popup.log" 2>/dev/null || true
}

# If the same panel just closed from focus-out on this bar-button click, treat it as a
# toggle instead of immediately reopening (#536).
_bar_panel_closed_just_now() {
  local app=$1 closed_file closed_app closed_ms now_ms delta
  closed_file=$(bar_panel_closed_file) || return 1
  [[ -f $closed_file ]] || return 1
  read -r closed_app closed_ms < "$closed_file" || return 1
  [[ $closed_app == "$app" && $closed_ms =~ ^[0-9]+$ ]] || return 1
  now_ms=$(date +%s%3N 2>/dev/null) || return 1
  [[ $now_ms =~ ^[0-9]+$ ]] || return 1
  delta=$((now_ms - closed_ms))
  if (( delta >= 0 && delta < 400 )); then
    rm -f "$closed_file"
    return 0
  fi
  return 1
}

# bar_panel_toggle APP: atomically claim or toggle the bar panel pidfile under flock.
# If APP is already claimed/open, signal it, wait briefly, clear the pidfile, and exit 0.
# If another bar panel is claimed/open, signal it and claim the pidfile for APP ($$)
# before returning so exec'd Python keeps the same PID and a rapid second click cancels it.
bar_panel_toggle() {
  local app=$1 file lockfile stored_app stored_pid tmp
  file=$(bar_panel_pidfile) || return 1
  lockfile=$(bar_panel_lockfile) || return 1
  exec 9>"$lockfile"
  if command -v flock >/dev/null 2>&1; then
    flock -x 9
  fi
  if [[ -f $file ]]; then
    read -r stored_app stored_pid _ < "$file" || true
    if [[ $stored_pid =~ ^[0-9]+$ ]] && kill -0 "$stored_pid" 2>/dev/null; then
      kill "$stored_pid" 2>/dev/null || true
      local _
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$stored_pid" 2>/dev/null || break
        sleep 0.05
      done
      rm -f "$file"
      if [[ $stored_app == "$app" ]]; then
        _bar_panel_debug_log "toggle app=$app stored_app=$stored_app stored_pid=$stored_pid alive=1 action=kill_and_toggle_exit"
        exec 9>&-
        exit 0
      fi
      _bar_panel_debug_log "toggle app=$app stored_app=$stored_app stored_pid=$stored_pid alive=1 action=kill_and_switch_open"
    else
      rm -f "$file"
      if _bar_panel_closed_just_now "$app"; then
        _bar_panel_debug_log "toggle app=$app stored_app=${stored_app:-} stored_pid=${stored_pid:-} alive=0 closed_just_now=1 action=toggle_exit"
        exec 9>&-
        exit 0
      fi
      _bar_panel_debug_log "toggle app=$app stored_app=${stored_app:-} stored_pid=${stored_pid:-} alive=0 closed_just_now=0 action=stale_open"
    fi
  else
    if _bar_panel_closed_just_now "$app"; then
      _bar_panel_debug_log "toggle app=$app pidfile=missing closed_just_now=1 action=toggle_exit"
      exec 9>&-
      exit 0
    fi
    _bar_panel_debug_log "toggle app=$app pidfile=missing closed_just_now=0 action=open"
  fi
  # Record the open generation (token) too, "APP PID TOKEN". Resident daemons use it
  # to ignore a close that belongs to an earlier open.
  local gen=0 genfile="$file.gen"
  if [[ -f $genfile ]]; then
    read -r gen < "$genfile" || gen=0
  fi
  [[ $gen =~ ^[0-9]+$ ]] || gen=0
  gen=$((gen + 1))
  printf '%s\n' "$gen" > "$genfile.tmp.$$" && mv -f "$genfile.tmp.$$" "$genfile"
  tmp="$file.tmp.$$"
  printf '%s %s %s\n' "$app" "$$" "$gen" > "$tmp"
  mv -f "$tmp" "$file"
  export DEMIARCH_BAR_PANEL_CLAIMED=1
  exec 9>&-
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
