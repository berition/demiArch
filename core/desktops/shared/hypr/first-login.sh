#!/usr/bin/env bash
# First login after a fresh install (demiArch #144): finish what the install could not, without
# asking for an update. autostart.lua runs "first-login.sh start" at every login, in place of
# "plugins.sh login"; on every login but the first it only loads the plugins, as before.
#
#   first-login.sh start     at login: on the first login, apply the Papirus-Dark icon theme
#                            (#142) and build the Hyprland plugins (#143), then load the plugins.
#                            Later logins: load the plugins only.
#   first-login.sh run       do the first-login setup now, even if it ran before (retries included)
#   first-login.sh status    one screen: done or pending, each step, the last run and its timings
#   first-login.sh log       the log of every run
#   first-login.sh dry-run   what the next login would do, changing nothing
#   first-login.sh reset     forget that it ran, so the next login does the first-login setup again
#
# Why first login: the install runs inside arch-chroot, where there is no session bus, so the
# gsettings icon theme stays Adwaita (#142), and the plugin build is skipped there (#143). A login
# session has the bus, and plugins.sh build needs no root and no password.
#
# The loading screen on a fresh install: there is only one loading screen, the login loading
# screen (loading.sh + loading.py). On the first login of a fresh install, loading.sh keeps that
# screen up while this setup runs, and changes its status text in place ("Setting up", then
# "Building Hyprland plugins") once the desktop is ready, for up to
# DEMIARCH_FIRST_LOGIN_SCREEN_MAX seconds (default 300). Esc, a key or a click closes the screen;
# the setup goes on in the background. This script never opens a screen of its own: it only
# reports that it started, which step it is on, and that it ended, in files in
# $XDG_RUNTIME_DIR that loading.sh reads.
#
# Existing installs: the install writes first-login-fresh (in the chroot, from the plugins module)
# for a new install only. An install that gets this through demiarch update has no such marker, so
# its first login after the update still runs the setup (which builds missing or stale plugins),
# but quietly: the loading screen only waits for the setup on a fresh install.
#
# State, in ~/.local/state/demiarch/:
#   first-login-fresh      written by the install, only for a fresh install
#   first-login-done       written when a run finished both steps; later logins skip the setup
#   first-login.log        every run, one line per action, with the time each step took
#   first-login-status     the last run: result, seconds, whether the screen was shown
# A step that failed is tried again at the next login. The first DEMIARCH_FIRST_LOGIN_TRIES
# (default 3) logins try it; after that it is left to demiarch update, as before.
set -uo pipefail

here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
done_marker=$state/first-login-done
log_file=$state/first-login.log
status_file=$state/first-login-status
tries_file=$state/first-login-tries
fresh_marker=$state/first-login-fresh
lock_file=$state/first-login.lock
plugins=$here/plugins.sh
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

runtime=$(_demiarch_runtime_dir) || exit 1
login_id=${HYPRLAND_INSTANCE_SIGNATURE:-none}
started_file=$runtime/demiarch-first-login.$(id -u).started
phase_file=$runtime/demiarch-first-login.$(id -u).phase
ended_file=$runtime/demiarch-first-login.$(id -u).ended
max_tries=${DEMIARCH_FIRST_LOGIN_TRIES:-3}
icon_theme=Papirus-Dark

log() {
  mkdir -p "$state" 2>/dev/null
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$log_file"
}

now() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }'; }

tries() { local n; n=$(cat "$tries_file" 2>/dev/null); [[ $n =~ ^[0-9]+$ ]] && echo "$n" || echo 0; }

# pending: the first-login setup still has to run (never finished, and tries left).
pending() { [[ ! -e $done_marker ]] && (( $(tries) < max_tries )); }

# ── the icon theme (#142) ─────────────────────────────────────────────────────────────────────
icon_marker() { echo "$state/icon-theme-default"; }

# icons_apply: the same step the icons module runs on install and update (desktop_icons_setup in
# the toolbox), which sets gsettings icon-theme to Papirus-Dark while it is still Adwaita and a
# session bus is there. The toolbox is found through this script's own link into it.
icons_apply() {
  local root=$here
  while [[ $root != / && ! -f $root/lib/apps.sh ]]; do root=$(dirname "$root"); done
  if [[ -f $root/lib/apps.sh && -f $root/lib/common.sh ]]; then
    (
      export DEMIARCH_ROOT=$root
      # shellcheck source=/dev/null
      source "$root/lib/common.sh" && source "$root/lib/desktop.sh" && desktop_icons_setup
    )
    return
  fi
  # No toolbox beside this script: the gsettings part of that step, done here.
  local marker current
  marker=$(icon_marker)
  [[ -e $marker ]] && return 0
  command -v gsettings >/dev/null 2>&1 || return 0
  gsettings list-keys org.gnome.desktop.interface 2>/dev/null | grep -qx icon-theme || return 0
  current=$(timeout 10 gsettings get org.gnome.desktop.interface icon-theme 2>/dev/null | tr -d "'\r\n")
  [[ -n $current ]] || return 0
  if [[ $current == Adwaita ]]; then
    timeout 10 gsettings set org.gnome.desktop.interface icon-theme "$icon_theme" 2>/dev/null || return 0
  fi
  mkdir -p "$state" && printf '%s\n' "$icon_theme" > "$marker"
}

icon_now() { timeout 10 gsettings get org.gnome.desktop.interface icon-theme 2>/dev/null | tr -d "'\r\n"; }

# ── the plugins (#143) ────────────────────────────────────────────────────────────────────────
plugins_skipped() { [[ -e $state/plugins-skip ]]; }

# ── progress for the login loading screen ─────────────────────────────────────────────────────
# loading.sh knows a fresh install's first-login setup is still to come from the markers on disk
# (first-login-fresh, no first-login-done), before this script has started. These files tell it
# what happens next, each tagged with this Hyprland session so a file left by an earlier login
# is ignored:
#   started   this setup began
#   phase     the step it is on, shown as the loading screen's status text
#   ended     this setup ended (finished, failed, or stopped)
report_started() { mkdir -p "$runtime" 2>/dev/null; printf '%s\n' "$login_id" > "$started_file"; }
report_phase()   { printf '%s\n%s\n' "$login_id" "$1" > "$phase_file.$$"; mv -f "$phase_file.$$" "$phase_file"; }
report_ended()   { printf '%s\n' "$login_id" > "$ended_file.$$"; mv -f "$ended_file.$$" "$ended_file"; }

worker=''
# pgid_of PID: the process group of PID.
pgid_of() { local st; st=$(cat "/proc/$1/stat" 2>/dev/null) || return 1; st=${st##*) }; set -- $st; echo "$3"; }
# running PID: PID exists and is not a zombie (kill -0 is also true for a zombie).
running() {
  local st
  st=$(awk '/^State:/ { print $2 }' "/proc/$1/status" 2>/dev/null) || return 1
  [[ -n $st && $st != Z ]]
}
# descendants PID: every child, grandchild, ... of PID.
descendants() {
  local c
  for c in $(pgrep -P "$1" 2>/dev/null); do echo "$c"; descendants "$c"; done
}
# stop_worker: on shutdown or a stop signal, end the background steps (plugins.sh build and its
# compilers) and their whole child tree, so nothing is left running in the session (a leftover
# build kept systemd waiting on the session's stop job). The worker runs in its own process
# group, so the group is signalled; any descendant outside it is signalled too. TERM first,
# then KILL for whatever is still there after 2 seconds.
stop_worker() {
  local pids p i alive
  [[ -n $worker ]] || return 0
  pids=$(descendants "$worker")
  if [[ $(pgid_of "$worker") == "$worker" && $worker != "$(pgid_of $$)" ]]; then
    kill -TERM -- "-$worker" 2>/dev/null
  fi
  kill -TERM "$worker" 2>/dev/null
  for p in $pids; do kill -TERM "$p" 2>/dev/null; done
  for (( i = 0; i < 20; i++ )); do
    alive=no
    running "$worker" && alive=yes
    for p in $pids; do running "$p" && alive=yes; done
    [[ $alive == no ]] && break
    sleep 0.1
  done
  if [[ $(pgid_of "$worker") == "$worker" && $worker != "$(pgid_of $$)" ]]; then
    kill -KILL -- "-$worker" 2>/dev/null
  fi
  kill -KILL "$worker" 2>/dev/null
  for p in $pids; do kill -KILL "$p" 2>/dev/null; done
  wait "$worker" 2>/dev/null
  worker=''
}
stop_and_exit() { stop_worker; report_ended; trap - EXIT; exit "$1"; }

# ── the setup ─────────────────────────────────────────────────────────────────────────────────
setup() {
  local start t icons_ok=yes plugins_ok=yes n result total
  mkdir -p "$state"
  # However this setup ends (finished, failed, or stopped), tell the login loading screen.
  trap 'stop_and_exit 143' TERM HUP
  trap 'stop_and_exit 130' INT
  trap 'report_ended' EXIT
  rm -f "$state/first-login-icons-failed" "$state/first-login-plugins-failed"
  exec 8>"$lock_file"
  if ! flock -n 8; then
    trap - EXIT TERM HUP INT
    log "another first-login setup is running; this login only loads the plugins"
    "$plugins" login
    return 0
  fi
  n=$(( $(tries) + 1 ))
  echo "$n" > "$tries_file"
  start=$(now)
  log "first-login setup started (try $n of $max_tries)"
  rm -f "$ended_file"
  report_started
  report_phase "Setting up"

  set -m
  (
    # Started with job control on, so this worker is the leader of its own process group and a
    # stop signal can end the whole build tree at once.
    t=$(now)
    icons_apply >> "$log_file" 2>&1
    if [[ -e $(icon_marker) ]]; then
      log "icon theme: settled, gsettings icon-theme is $(icon_now) ($(since "$t")s)"
    else
      : > "$state/first-login-icons-failed"
      log "icon theme: not settled yet (no session bus or no gsettings?) ($(since "$t")s)"
    fi

    t=$(now)
    report_phase "Building Hyprland plugins"
    if plugins_skipped; then
      log "plugins: turned off ($state/plugins-skip exists), not built"
    elif "$plugins" build >> "$log_file" 2>&1; then
      log "plugins: built in $(since "$t")s"
    else
      : > "$state/first-login-plugins-failed"
      log "plugins: the build did not finish, after $(since "$t")s (see plugins-build-*.log)"
    fi
    since "$t" > "$state/first-login-plugin-seconds"
  ) 8>&- &
  worker=$!
  set +m
  while kill -0 "$worker" 2>/dev/null; do wait "$worker" 2>/dev/null; done

  [[ -e $state/first-login-icons-failed ]] && icons_ok=no
  [[ -e $state/first-login-plugins-failed ]] && plugins_ok=no
  rm -f "$state/first-login-icons-failed" "$state/first-login-plugins-failed"

  # Load what is built now, in this session. While a failed step is still going to be tried again
  # at the next login, plugins.sh login does not send its "Hyprland plugins skipped ... Run:
  # demiarch update" notice; the notice is allowed once the tries are used up.
  if [[ $icons_ok == yes && $plugins_ok == yes ]] || (( n >= max_tries )); then
    "$plugins" login
  else
    DEMIARCH_PLUGINS_QUIET=1 "$plugins" login
  fi

  total=$(since "$start")
  if [[ $icons_ok == yes && $plugins_ok == yes ]]; then
    result='done'
    : > "$done_marker"
  elif (( n >= max_tries )); then
    result=gave-up
  else
    result=retry
  fi
  {
    echo "result=$result"
    echo "finished=$(date '+%Y-%m-%d %H:%M:%S')"
    echo "seconds=$total"
    echo "plugin_build_seconds=$(cat "$state/first-login-plugin-seconds")"
    echo "icons=$icons_ok"
    echo "plugins=$plugins_ok"
    echo "try=$n"
  } > "$status_file"
  log "first-login setup $result in ${total}s"
  return 0
}

start() {
  if pending; then setup; else "$plugins" login; fi
}

status() {
  local k
  if [[ -e $done_marker ]]; then echo "First login setup: done"
  elif (( $(tries) >= max_tries )); then echo "First login setup: not finished after $(tries) tries; left to demiarch update"
  elif (( $(tries) > 0 )); then echo "First login setup: not finished, tried $(tries) of $max_tries times; the next login tries again"
  else echo "First login setup: pending (runs at the next login)"; fi
  if [[ -e $(icon_marker) ]]; then echo "Icon theme: settled (gsettings icon-theme: $(icon_now))"
  else echo "Icon theme: not settled yet (gsettings icon-theme: $(icon_now))"; fi
  if plugins_skipped; then echo "Plugins: turned off ($state/plugins-skip exists)"
  else "$plugins" list 2>&1 | sed 's/^/  /'; fi
  if [[ -e $fresh_marker ]]; then
    echo "Loading screen: on a fresh install's first login it stays up while the setup runs"
  fi
  if [[ -f $status_file ]]; then
    echo "Last run:"
    while IFS= read -r k; do echo "  $k"; done < "$status_file"
  else
    echo "Last run: none"
  fi
}

case ${1:-status} in
  start)   start ;;
  run)     setup ;;
  status)  status ;;
  log)     if [[ -f $log_file ]]; then cat "$log_file"; else echo "No first-login run yet."; fi ;;
  dry-run)
    if pending; then
      echo "The next login runs the first-login setup: the Papirus-Dark icon theme, then the Hyprland plugin build, then loads the plugins."
      [[ -e $fresh_marker ]] && echo "On this fresh install the login loading screen stays up while the setup runs."
    else
      echo "The next login only loads the Hyprland plugins."
    fi ;;
  reset)   rm -f "$done_marker" "$tries_file"; echo "The next login runs the first-login setup again." ;;
  -h|--help|help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) sed -n '2,13p' "$0" >&2; exit 1 ;;
esac
