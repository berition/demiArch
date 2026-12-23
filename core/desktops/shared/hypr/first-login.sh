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
# The "Setting up" screen: the setup is timed on this computer. It runs quietly in the background
# and the screen only appears if the setup is still going after DEMIARCH_FIRST_LOGIN_SCREEN_AFTER
# seconds (default 3). Esc, a key or a click closes the screen; the setup goes on.
#
# State, in ~/.local/state/demiarch/:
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
lock_file=$state/first-login.lock
plugins=$here/plugins.sh
screen_after=${DEMIARCH_FIRST_LOGIN_SCREEN_AFTER:-3}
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

# ── the "Setting up" screen ───────────────────────────────────────────────────────────────────
screen_pid=''
screen_shown=no
screen_show() {
  command -v python3 >/dev/null 2>&1 || return 0
  [[ -f $here/loading.py ]] || return 0
  # --setup: "Setting up" under the mark, and up for as long as the setup takes (1 hour at most).
  python3 "$here/loading.py" --setup >/dev/null 2>&1 &
  screen_pid=$!
  screen_shown=yes
  log "the setup is still going after ${screen_after}s: showing the Setting up screen"
}
screen_hide() {
  [[ -n $screen_pid ]] || return 0
  kill -USR1 "$screen_pid" 2>/dev/null
  wait "$screen_pid" 2>/dev/null
  screen_pid=''
}

# ── the setup ─────────────────────────────────────────────────────────────────────────────────
setup() {
  local start t icons_ok=yes plugins_ok=yes n result total watcher=''
  mkdir -p "$state"
  rm -f "$state/first-login-steps-ended" "$state/first-login-icons-failed" "$state/first-login-plugins-failed"
  exec 8>"$lock_file"
  if ! flock -n 8; then
    log "another first-login setup is running; this login only loads the plugins"
    "$plugins" login
    return 0
  fi
  n=$(( $(tries) + 1 ))
  echo "$n" > "$tries_file"
  start=$(now)
  log "first-login setup started (try $n of $max_tries)"

  # The steps run in the background, so this shell can react to the timer while they run.
  (
    t=$(now)
    icons_apply >> "$log_file" 2>&1
    if [[ -e $(icon_marker) ]]; then
      log "icon theme: settled, gsettings icon-theme is $(icon_now) ($(since "$t")s)"
    else
      : > "$state/first-login-icons-failed"
      log "icon theme: not settled yet (no session bus or no gsettings?) ($(since "$t")s)"
    fi

    t=$(now)
    if plugins_skipped; then
      log "plugins: turned off ($state/plugins-skip exists), not built"
    elif "$plugins" build >> "$log_file" 2>&1; then
      log "plugins: built in $(since "$t")s"
    else
      : > "$state/first-login-plugins-failed"
      log "plugins: the build did not finish, after $(since "$t")s (see plugins-build-*.log)"
    fi
    since "$t" > "$state/first-login-plugin-seconds"
    : > "$state/first-login-steps-ended"
  ) 8>&- &
  local worker=$!

  # The screen appears only if the setup is still going after $screen_after seconds.
  if [[ $screen_after =~ ^[0-9]+([.][0-9]+)?$ ]]; then
    # The trap goes in before the timer starts, so a timer that fires at once (0 seconds) can
    # never reach a login script that has no USR1 handler yet and end it.
    trap '[[ -e $state/first-login-steps-ended ]] || screen_show' USR1
    ( sleep "$screen_after"; kill -USR1 $$ 2>/dev/null ) 8>&- &
    watcher=$!
  fi
  while kill -0 "$worker" 2>/dev/null; do wait "$worker" 2>/dev/null; done
  if [[ -n $watcher ]]; then
    trap ':' USR1
    pkill -P "$watcher" 2>/dev/null
    kill "$watcher" 2>/dev/null
    wait "$watcher" 2>/dev/null
  fi
  trap ':' USR1
  screen_hide

  [[ -e $state/first-login-icons-failed ]] && icons_ok=no
  [[ -e $state/first-login-plugins-failed ]] && plugins_ok=no
  rm -f "$state/first-login-icons-failed" "$state/first-login-plugins-failed" "$state/first-login-steps-ended"

  # Load what is built now, in this session.
  "$plugins" login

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
    echo "screen_shown=$screen_shown"
    echo "icons=$icons_ok"
    echo "plugins=$plugins_ok"
    echo "try=$n"
  } > "$status_file"
  log "first-login setup $result in ${total}s (Setting up screen shown: $screen_shown)"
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
  echo "Setting up screen: appears only if the setup is still going after ${screen_after}s"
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
      echo "The Setting up screen appears only if that is still going after ${screen_after}s."
    else
      echo "The next login only loads the Hyprland plugins."
    fi ;;
  reset)   rm -f "$done_marker" "$tries_file"; echo "The next login runs the first-login setup again." ;;
  -h|--help|help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) sed -n '2,13p' "$0" >&2; exit 1 ;;
esac
