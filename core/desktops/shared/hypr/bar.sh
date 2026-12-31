#!/usr/bin/env bash
# Start, show, hide, toggle, reload, restart, or configure demiarch-bar (demiArch #278).
# Super+Shift+B toggles it.
#
#   bar.sh start            start demiarch-bar (hidden if ~/.config/hypr/bar.hide exists)
#   bar.sh toggle           hide or show the bar, starting it if needed
#   bar.sh show             make sure the bar is visible
#   bar.sh hide             hide the bar
#   bar.sh reload           reload matugen colors & settings in-place (SIGUSR2)
#   bar.sh restart          restart a running bar (fades out and back in); replaces a running
#                           Waybar with demiarch-bar, and starts demiarch-bar when no bar runs
#                           unless the session is hidden
#   bar.sh status [--json]  show current bar state, config, and last action
#   bar.sh last             print the last recorded action
#   bar.sh auto-hide [...]  inspect or toggle Windows-style bar auto-hide (off by default)
#   bar.sh get|set|geometry|reset [...]  inspect or change bar settings via CLI
#                                        (popup_dim on/off, popup_dim_opacity 0..1)
#   bar.sh settings [--dump]  open Bar settings, or print the current settings as JSON
#
# Create the empty file ~/.config/hypr/bar.hide to start with the bar hidden. demiarch-bar
# owns the initial bar.hide check on startup and toggles visibility on SIGUSR1, so the bar
# keeps running while hidden without any post-launch double-toggle.
set -euo pipefail

script_dir=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
hide_file=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bar.hide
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

runtime_base=$(_demiarch_runtime_dir) || exit 1
state_file=$runtime_base/demiarch-bar.hidden
runtime_dir=$runtime_base/demiarch-bar
pid_file=$runtime_dir/pid
lock_file=$runtime_dir/bar.lock
log_file=$runtime_dir/bar.log
state_log_dir=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
state_log_file=$state_log_dir/bar.log

bar_py() {
  local installed=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/demiarch-bar.py
  if [[ -r $installed ]]; then
    printf '%s' "$installed"
  else
    printf '%s' "$script_dir/demiarch-bar.py"
  fi
}

pid_is_bar() {
  local pid=$1
  [[ $pid =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null || return 1
  if [[ -r /proc/$pid/cmdline ]]; then
    tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'demiarch-bar\.py' || return 1
  fi
  return 0
}

running() {
  if [[ -r $pid_file ]]; then
    local pid
    read -r pid < "$pid_file" 2>/dev/null || pid=""
    if pid_is_bar "$pid"; then
      return 0
    fi
    rm -f "$pid_file" 2>/dev/null || true
  fi
  pgrep -f -u "$(id -u)" 'demiarch-bar\.py run' >/dev/null 2>&1
}

signal_bar() {
  local sig=$1
  pkill "-$sig" -f -u "$(id -u)" 'demiarch-bar\.py run' 2>/dev/null || true
}

mirror_state_log() {
  local line=$1
  mkdir -p "$state_log_dir" 2>/dev/null || return 0
  printf '%s\n' "$line" >> "$state_log_file" 2>/dev/null || return 0
  if command -v tail >/dev/null && command -v wc >/dev/null; then
    local lines
    lines=$(wc -l < "$state_log_file" 2>/dev/null || printf '0')
    lines=${lines//[[:space:]]/}
    if [[ $lines =~ ^[0-9]+$ ]] && (( lines > 250 )); then
      local tmp="$state_log_file.tmp.$$"
      if tail -n 200 "$state_log_file" > "$tmp" 2>/dev/null; then
        mv -f "$tmp" "$state_log_file" 2>/dev/null || rm -f "$tmp" 2>/dev/null || true
      else
        rm -f "$tmp" 2>/dev/null || true
      fi
    fi
  fi
}

with_lock() {
  mkdir -p "$runtime_dir" 2>/dev/null || true
  if command -v flock >/dev/null && { exec 9>"$lock_file"; } 2>/dev/null; then
    flock -w 10 9 || true
    local rc=0
    "$@" || rc=$?
    { exec 9>&-; } 2>/dev/null || true
    return "$rc"
  fi
  "$@"
}

resolve_session_env() {
  local uid rt inst newest="" newest_wl=""
  uid=$(id -u)
  if [[ -z ${XDG_RUNTIME_DIR:-} && -d /run/user/$uid ]]; then
    export XDG_RUNTIME_DIR=/run/user/$uid
  fi
  rt=${XDG_RUNTIME_DIR:-}
  if [[ -n $rt && -z ${WAYLAND_DISPLAY:-} ]]; then
    for inst in "$rt"/wayland-*; do
      [[ -S $inst ]] || continue
      if [[ -z $newest_wl || $inst -nt $newest_wl ]]; then
        newest_wl=$inst
      fi
    done
    if [[ -n $newest_wl ]]; then
      export WAYLAND_DISPLAY=${newest_wl##*/}
    fi
  fi
  if [[ -n $rt && -d $rt/hypr && -z ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; then
    for inst in "$rt"/hypr/*/; do
      [[ -d $inst ]] || continue
      inst=${inst%/}
      [[ -S $inst/.socket.sock || -S $inst/.socket2.sock ]] || continue
      if [[ -z $newest || $inst -nt $newest ]]; then
        newest=$inst
      fi
    done
    if [[ -n $newest ]]; then
      export HYPRLAND_INSTANCE_SIGNATURE=${newest##*/}
    fi
  fi
}

find_layer_shell_preload() {
  local candidate
  for candidate in \
    /usr/lib/libgtk-layer-shell.so \
    /usr/lib/libgtk-layer-shell.so.0 \
    /usr/lib64/libgtk-layer-shell.so \
    /usr/lib64/libgtk-layer-shell.so.0; do
    if [[ -f $candidate ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  if command -v ldconfig >/dev/null 2>&1; then
    candidate=$(ldconfig -p 2>/dev/null | grep -m1 'libgtk-layer-shell\.so' | sed 's/.*=> //') || candidate=""
    if [[ -n $candidate && -f $candidate ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  fi
  return 0
}

start() {
  local preserve_hidden=${1:-0}
  local py
  py=$(bar_py)
  [[ -r $py ]] || { echo "demiarch-bar.py not found" >&2; return 1; }
  command -v python3 >/dev/null || { echo "python3 is not installed" >&2; return 1; }
  running && return 0

  resolve_session_env

  # Ensure the matugen palette file exists so the bar and panels share colors immediately.
  local colors=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/colors.css default=""
  # updates.sh is linked into ~/.config/waybar from the toolbox, next to the default colors.css.
  local helper=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/updates.sh
  if [[ -e $helper ]]; then
    default=$(dirname "$(readlink -f "$helper")")/colors.css
  fi
  if [[ ! -e $colors && -n $default && -f $default ]]; then
    mkdir -p "$(dirname "$colors")"
    cp "$default" "$colors"
  fi
  mkdir -p "$runtime_dir"
  if (( preserve_hidden )); then
    touch "$state_file"
  elif [[ ! -e $hide_file ]]; then
    # An explicit start comes up visible: drop a stale hidden marker left by an earlier session.
    rm -f "$state_file"
  fi

  # Keep startup output out of the caller's stdout, but record it so a failed start can be read.
  local log=$log_file
  if ! : >> "$log" 2>/dev/null; then
    log=/dev/null
  fi

  local preload
  preload=$(find_layer_shell_preload)

  local -a launch_env=()
  if [[ -n ${WAYLAND_DISPLAY:-} ]]; then
    if [[ -z ${GDK_BACKEND:-} || ${GDK_BACKEND:-} == *,* ]]; then
      launch_env+=("GDK_BACKEND=wayland")
    fi
  fi
  if [[ -n $preload ]]; then
    launch_env+=("LD_PRELOAD=${preload}${LD_PRELOAD:+:$LD_PRELOAD}")
  fi

  local ts start_line
  ts=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || printf 'now')
  start_line="[$ts] bar.sh: starting $py (WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-unset} HYPRLAND_INSTANCE_SIGNATURE=${HYPRLAND_INSTANCE_SIGNATURE:-unset} preload=${preload:-none})"
  printf '%s\n' "$start_line" >>"$log" 2>/dev/null || true
  mirror_state_log "$start_line"

  # Detach from the caller's terminal (new session via setsid, or nohup) with stdin from
  # /dev/null, so the bar survives when the terminal that ran "demiarch update" closes (SIGHUP).
  # Ignore reload/toggle/RT signals across execve so matugen (SIGUSR2) or updates.sh (RTMIN+8)
  # cannot kill python3 before demiarch-bar.py installs its own handlers; Python overrides SIG_IGN.
  local -a detach=(nohup)
  if command -v setsid >/dev/null 2>&1; then
    detach=(setsid)
  fi
  local child_pid
  (
    { exec 9>&-; } 2>/dev/null || true
    trap '' USR1 USR2 HUP RTMIN+8 RTMIN+9 RTMIN+10 2>/dev/null || trap '' USR1 USR2 HUP
    if (( ${#launch_env[@]} )); then
      exec "${detach[@]}" env "${launch_env[@]}" python3 "$py" run
    else
      exec "${detach[@]}" python3 "$py" run
    fi
  ) </dev/null >>"$log" 2>&1 &
  child_pid=$!

  sleep 0.15
  if ! kill -0 "$child_pid" 2>/dev/null && ! running; then
    local dead_rc=0 fail_ts fail_line
    wait "$child_pid" 2>/dev/null || dead_rc=$?
    fail_ts=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || printf 'now')
    fail_line="[$fail_ts] bar.sh: demiarch-bar exited immediately after start (exit=$dead_rc)"
    printf '%s\n' "$fail_line" >>"$log" 2>/dev/null || true
    mirror_state_log "$fail_line"
  else
    disown "$child_pid" 2>/dev/null || true
  fi
}

flip() { signal_bar USR1; }

reload_bar() {
  running || return 0
  signal_bar USR2
}

waybar_running() {
  pgrep -x -u "$(id -u)" waybar >/dev/null 2>&1
}

stop_waybar() {
  pkill -x -u "$(id -u)" waybar 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    waybar_running || break
    sleep 0.1
  done
  waybar_running && pkill -KILL -x -u "$(id -u)" waybar 2>/dev/null || true
}

stop_bar() {
  signal_bar TERM
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    running || break
    sleep 0.1
  done
  if running; then
    signal_bar KILL
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      running || break
      sleep 0.1
    done
  fi
  rm -f "$pid_file"
}

# Restart the bar. A session still running Waybar (an upgrade through "demiarch update") has
# Waybar replaced by demiarch-bar. When neither bar is running, start demiarch-bar unless the
# session is explicitly hidden (bar.hide, or the runtime hidden marker).
restart() {
  local bar_was=0 waybar_was=0 should_hide=0
  running && bar_was=1
  waybar_running && waybar_was=1
  if [[ -e $hide_file ]]; then
    should_hide=1
  elif [[ -e $state_file ]] && (( bar_was || ! waybar_was )); then
    # Replacing a visible Waybar ignores a stale runtime hidden marker left by an earlier
    # session; start() clears it. Restarting a hidden demiarch-bar keeps it hidden.
    should_hide=1
  fi
  if (( ! bar_was && ! waybar_was && should_hide )); then
    return 0
  fi
  (( bar_was )) && stop_bar
  (( waybar_was )) && stop_waybar
  start "$should_hide"
}

toggle_bar() {
  if ! running; then
    start 0
  elif [[ -e $state_file ]]; then
    flip && rm -f "$state_file"
  else
    flip && touch "$state_file"
  fi
}

show_bar() {
  if ! running; then
    start 0
  elif [[ -e $state_file ]]; then
    flip && rm -f "$state_file"
  fi
}

hide_bar() {
  if running && [[ ! -e $state_file ]]; then
    flip && touch "$state_file"
  fi
}

case ${1:-toggle} in
  settings)
    shift
    if command -v python3 >/dev/null && [[ -f $script_dir/bar-settings.py ]]; then
      if (( $# == 0 )) && [[ -f $script_dir/settings-window.py ]]; then
        # Open this panel as a page of the combined Settings window (#661).
        unset DEMIARCH_ROFI_ANCHOR
        exec python3 "$script_dir/settings-window.py" bar
      fi
      exec python3 "$script_dir/bar-settings.py" "$@"
    fi
    echo "bar.sh: python3 or bar-settings.py is missing, so the Bar settings window cannot open" >&2
    exit 1 ;;
  start)
    with_lock start 0 ;;
  toggle)
    with_lock toggle_bar ;;
  show)
    with_lock show_bar ;;
  hide)
    with_lock hide_bar ;;
  reload)
    reload_bar ;;
  restart)
    with_lock restart ;;
  status|last|get|set|auto-hide|geometry|reset)
    exec python3 "$(bar_py)" "$@" ;;
  *)
    echo "Usage: ${0##*/} start|toggle|show|hide|reload|restart|status|last|get|set|auto-hide|geometry|reset|settings" >&2
    exit 1 ;;
esac
