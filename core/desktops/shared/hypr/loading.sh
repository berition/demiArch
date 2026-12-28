#!/usr/bin/env bash
# The login loading screen: the dA mark fullscreen on the wallpaper colors (loading.py, a GTK
# layer-shell overlay) while the desktop comes up. autostart.lua starts it first.
#
#   loading.sh start   show it, wait until the desktop is ready, then fade it out
#   loading.sh off     never show it again (creates ~/.config/hypr/loading.disable)
#   loading.sh on      show it at every login again
#
# Ready means: the wallpaper is set (swaybg for pictures, mpvpaper for videos), the bar (demiarch-bar, or Waybar before
# an upgrade replaces it) and swaync run, the tray is up
# (StatusNotifierWatcher), and, when the Hyprland plugins are built, they are loaded. Once the
# desktop is ready it also waits until every enabled Startup Manager app (kind "app") with
# wait_on_login enabled (the default) has a
# window, matched in "hyprctl clients" by window class or by the window process (#243). Startup
# commands, which are often background or terminal commands, are not waited for. It
# never waits longer than 15 seconds. It also ends on Esc, any key or a click (loading.py), and
# loading.py ends itself after 20 seconds, so it cannot trap anyone. DEMIARCH_LOADING=0 in the
# environment skips it for one session. Without python-gobject, gtk-layer-shell or a
# layer-shell compositor the login just has no loading screen.
#
# First login of a fresh install: this is the only loading screen. While the first-login setup
# (first-login.sh: icon theme and Hyprland plugin build) is still to run or running, the same
# screen stays up after the desktop is ready, for up to DEMIARCH_FIRST_LOGIN_SCREEN_MAX seconds
# (default 300), and ends as soon as the setup ends. Once the desktop is ready and only the setup
# remains, its status text changes in place from "Loading session" to the setup's step
# ("Setting up", then "Building Hyprland plugins"). That the setup is still to come is known
# from the markers on disk (first-login-fresh written by the install, no first-login-done, tries
# left), so it does not matter whether first-login.sh has started yet. first-login.sh reports
# its progress in $XDG_RUNTIME_DIR, tagged with this Hyprland session:
#   demiarch-first-login.<uid>.started / .phase / .ended
# Esc, a key or a click still closes the screen at once; the setup goes on in the background.
set -uo pipefail

config=${XDG_CONFIG_HOME:-$HOME/.config}
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
disable=$config/hypr/loading.disable
timeout=${DEMIARCH_LOADING_TIMEOUT:-15}
uid=$(id -u)
startup_config=$config/demiarch/startup.json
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
first_login_lock=$state/first-login.lock
first_login_started=$runtime/demiarch-first-login.$uid.started
first_login_phase=$runtime/demiarch-first-login.$uid.phase
first_login_ended=$runtime/demiarch-first-login.$uid.ended
status_file=$runtime/demiarch-loading.$uid.status
setup_max=${DEMIARCH_FIRST_LOGIN_SCREEN_MAX:-300}
[[ $setup_max =~ ^[0-9]+$ ]] && (( setup_max > 0 )) || setup_max=300
max_tries=${DEMIARCH_FIRST_LOGIN_TRIES:-3}
[[ $max_tries =~ ^[0-9]+$ ]] || max_tries=3

# tagged FILE: FILE was written by first-login.sh in this Hyprland session.
tagged() { [[ -f $1 ]] && [[ $(head -n 1 "$1" 2>/dev/null) == "$login_id" ]]; }

# first_login_lock_held: a first-login setup holds its lock right now.
first_login_lock_held() {
  [[ -e $first_login_lock ]] || return 1
  ! flock -n "$first_login_lock" true 2>/dev/null
}

# fresh_setup_expected: this login is the first login of a fresh install and the first-login
# setup still has to run (or is running). Read from disk, so it is right even before
# first-login.sh has started.
fresh_setup_expected() {
  local n
  [[ -e $state/first-login-fresh && ! -e $state/first-login-done ]] || return 1
  tagged "$first_login_ended" && return 1
  n=$(cat "$state/first-login-tries" 2>/dev/null); [[ $n =~ ^[0-9]+$ ]] || n=0
  (( n < max_tries )) || first_login_lock_held
}

# fresh_setup_pending: the fresh install's first-login setup has not ended yet.
fresh_setup_pending() {
  fresh_setup_expected || return 1
  if tagged "$first_login_started"; then
    # Started in this session: over once it reported the end, or once it no longer holds its
    # lock (it was killed before it could report).
    first_login_lock_held
  else
    # Not started yet in this session. A setup from an earlier session may still hold the lock;
    # otherwise keep waiting for it to start.
    return 0
  fi
}

# show_setup_status: the status text becomes the setup's current step, in place.
show_setup_status() {
  local text='Setting up' current
  if tagged "$first_login_phase"; then
    text=$(sed -n '2p' "$first_login_phase" 2>/dev/null)
    [[ -n $text ]] || text='Setting up'
  fi
  current=$(cat "$status_file" 2>/dev/null)
  [[ $current == "$text" ]] || printf '%s\n' "$text" > "$status_file"
}

# Pictures are shown by swaybg, videos by mpvpaper (wallpaper.sh renderer_pids). Either one
# means the wallpaper is up; checking swaybg alone held the screen for the whole timeout
# whenever a video wallpaper was active.
ready_wallpaper() {
  pgrep -u "$uid" -x swaybg >/dev/null || pgrep -u "$uid" -x mpvpaper >/dev/null
}
ready_bar() {
  { pgrep -u "$uid" -f 'demiarch-bar\.py run' >/dev/null || pgrep -u "$uid" -x waybar >/dev/null; } &&
    pgrep -u "$uid" -x swaync >/dev/null
}
ready_tray()      { busctl --user list 2>/dev/null | grep -q 'org.kde.StatusNotifierWatcher'; }
# Only when the plugins were built here, and not skipped: otherwise there is nothing to wait for.
ready_plugins() {
  [[ -f $state/plugins-built && ! -f $state/plugins-skip ]] || return 0
  hyprctl plugin list 2>/dev/null | grep -qiE 'hyprfocus|borders-plus-plus|dynamic.cursors'
}
ready() { ready_wallpaper && ready_bar && ready_tray && ready_plugins; }

# startup_apps_open: every enabled Startup Manager app has opened a window.
# An app counts as open when a window's class or initial class is its desktop entry's
# StartupWMClass or its desktop id (without .desktop), or when the window's process, or one of
# its parents, runs the app's command. Without startup.json, jq, hyprctl or python3 there is
# nothing to wait for.
startup_apps_open() {
  local clients
  [[ -f $startup_config ]] || return 0
  command -v jq >/dev/null && command -v hyprctl >/dev/null && command -v python3 >/dev/null || return 0
  jq -e 'type == "object" and (.items | type) == "array"
         and any(.items[]; .enabled == true and .kind == "app" and (.wait_on_login != false))' "$startup_config" >/dev/null 2>&1 || return 0
  clients=$(hyprctl clients -j 2>/dev/null) || return 1
  STARTUP_CLIENTS=$clients python3 - "$startup_config" <<'PY'
import json, os, shlex, sys

try:
    items = json.load(open(sys.argv[1])).get("items", [])
except Exception:
    sys.exit(0)
try:
    clients = json.loads(os.environ.get("STARTUP_CLIENTS") or "")
except Exception:
    sys.exit(1)
if not isinstance(clients, list):
    sys.exit(1)

apps = [i for i in items if isinstance(i, dict) and i.get("enabled") is True and i.get("kind") == "app" and i.get("wait_on_login") is not False]
if not apps:
    sys.exit(0)

home = os.path.expanduser("~")
data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local/share")
data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
app_dirs = [os.path.join(d, "applications") for d in [data_home] + data_dirs if d]

def desktop_entry(desktop_id):
    """StartupWMClass and Exec program of the installed entry with this desktop id."""
    if not desktop_id:
        return "", ""
    name = desktop_id if desktop_id.endswith(".desktop") else desktop_id + ".desktop"
    for directory in app_dirs:
        for root, dirs, files in os.walk(directory):
            dirs.sort()
            for f in sorted(files):
                if not f.endswith(".desktop"):
                    continue
                full = os.path.join(root, f)
                rel = os.path.relpath(full, directory).replace(os.sep, "-")
                if rel != name:
                    continue
                wmclass, program, group = "", "", False
                try:
                    lines = open(full, encoding="utf-8", errors="replace").read().splitlines()
                except OSError:
                    return "", ""
                for line in lines:
                    line = line.strip()
                    if line.startswith("["):
                        group = line == "[Desktop Entry]"
                        continue
                    if not group or "=" not in line:
                        continue
                    key, value = (x.strip() for x in line.split("=", 1))
                    if key == "StartupWMClass":
                        wmclass = value
                    elif key == "Exec" and not program:
                        try:
                            args = shlex.split(value)
                        except ValueError:
                            args = value.split()
                        program = args[0] if args else ""
                return wmclass, program
    return "", ""

WRAPPERS = {"env", "flatpak", "gio", "gtk-launch", "dex", "uwsm"}

def command_program(command):
    """The program a command starts; for wrappers such as flatpak, the wrapped program or app id."""
    try:
        args = shlex.split(command or "")
    except ValueError:
        args = (command or "").split()
    while args:
        head = os.path.basename(args[0])
        if head in WRAPPERS or ("=" in args[0] and not args[0].startswith(("/", "."))):
            args = args[1:]
            while args and (args[0].startswith("-") or args[0] in ("app", "launch", "run")):
                args = args[1:]
            continue
        return args[0]
    return ""

def proc_args(pid):
    try:
        raw = open("/proc/%d/cmdline" % pid, "rb").read()
    except OSError:
        return []
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]

def parent_of(pid):
    try:
        for line in open("/proc/%d/status" % pid):
            if line.startswith("PPid:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0

def process_chain(pid):
    """The window's process and its parents, up to the session."""
    chain, seen = [], set()
    while isinstance(pid, int) and pid > 1 and pid not in seen and len(chain) < 12:
        seen.add(pid)
        chain.append(pid)
        pid = parent_of(pid)
    return chain

windows = []
for c in clients:
    if not isinstance(c, dict):
        continue
    classes = {str(c.get("class") or "").casefold(), str(c.get("initialClass") or "").casefold()} - {""}
    pid = c.get("pid")
    windows.append((classes, process_chain(pid if isinstance(pid, int) else 0)))

def runs_program(chain, programs):
    names = {os.path.basename(p).casefold() for p in programs if p}
    if not names:
        return False
    for pid in chain:
        args = proc_args(pid)
        if not args:
            continue
        if os.path.basename(args[0]).casefold() in names:
            return True
        # Wrappers such as flatpak or env keep the program in their arguments.
        if any(os.path.basename(a).casefold() in names for a in args[1:4]):
            return True
    return False

for app in apps:
    desktop_id = str(app.get("desktop") or "")
    wmclass, exec_program = desktop_entry(desktop_id)
    stem = desktop_id[:-len(".desktop")] if desktop_id.endswith(".desktop") else desktop_id
    wanted = {x.casefold() for x in (wmclass, stem) if x}
    programs = [command_program(str(app.get("command") or "")), exec_program]
    opened = False
    for classes, chain in windows:
        if classes & wanted or runs_program(chain, programs):
            opened = True
            break
    if not opened:
        sys.exit(1)
sys.exit(0)
PY
}

# Notification pop-ups while the screen is up (#358). swaync pop-ups are held back with a swaync
# inhibitor (swaync-client --inhibitor-add), not with Do Not Disturb: the inhibitor never touches
# the saved DND state, so a user who had DND on keeps it, and one who had it off gets it back.
# Notifications sent meanwhile still go to the notification panel. swaync starts after this
# script (autostart.lua), and inhibitors live only in the running swaync, so a small watcher
# keeps the inhibitor in place for as long as the screen is up: it adds it once swaync answers,
# and adds it again if swaync is restarted meanwhile. When the screen ends, on any path (ready,
# timeout, Esc, a key or a click, or loading.sh being stopped), the inhibitor is removed. If
# loading.sh is killed outright, the watcher sees that its owner is gone and removes it.
# Every change runs under a lock and re-reads the marker, so a late add can never land after
# the removal. swaync-client is called with --skip-wait so it never waits for swaync.
notify_marker=$runtime/demiarch-loading.$uid.notifications
notify_lock=$runtime/demiarch-loading.$uid.notifications.lock
notify_inhibitor=demiarch-loading

swaync_ctl() {
  command -v swaync-client >/dev/null 2>&1 || return 0
  if command -v timeout >/dev/null 2>&1; then
    timeout 2 swaync-client --skip-wait "$@" >/dev/null 2>&1 || true
  else
    swaync-client --skip-wait "$@" >/dev/null 2>&1 || true
  fi
}

# notifications_owner_alive: the marker exists and the loading.sh that wrote it still runs.
notifications_owner_alive() {
  local owner
  [[ -f $notify_marker ]] || return 1
  owner=$(sed -n '2p' "$notify_marker" 2>/dev/null || true)
  [[ $owner =~ ^[0-9]+$ ]] && kill -0 "$owner" 2>/dev/null
}

# notifications_sync: add the inhibitor while the screen is up, remove it otherwise.
notifications_sync() {
  (
    flock -w 5 8 || exit 0
    if notifications_owner_alive; then
      swaync_ctl --inhibitor-add "$notify_inhibitor"
    else
      swaync_ctl --inhibitor-remove "$notify_inhibitor"
    fi
  ) 8>"$notify_lock"
}

hold_notifications() {
  printf '%s\n%s\n' "$login_id" "$$" > "$notify_marker"
  notifications_sync
  (
    exec 9>&-
    trap '' HUP
    while notifications_owner_alive; do
      notifications_sync
      sleep 0.1
    done
    notifications_sync
    # A marker whose owner is gone is stale; a newer loading screen's marker is left alone.
    if [[ -f $notify_marker ]] && ! notifications_owner_alive; then rm -f "$notify_marker"; fi
  ) >/dev/null 2>&1 &
}

release_notifications() {
  # bash runs the EXIT trap in command substitutions and subshells too (the watcher's, for one);
  # only the loading.sh process itself releases.
  [[ $BASHPID == "$$" ]] || return 0
  [[ -f $notify_marker ]] || return 0
  # Only the loading screen that holds the marker releases it.
  [[ $(sed -n '2p' "$notify_marker" 2>/dev/null) == "$$" ]] || return 0
  rm -f "$notify_marker"
  notifications_sync
}

start() {
  [[ -e $disable || ${DEMIARCH_LOADING:-1} == 0 ]] && exit 0
  command -v python3 >/dev/null || exit 0
  exec 9>"$runtime/demiarch-loading.$uid.lock"
  flock -n 9 || exit 0
  trap release_notifications EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  local pid i desktop_ready=no extended=no limit=$timeout
  local -a overlay_args=()
  rm -f "$status_file"
  printf '%s\n' 'Loading session' > "$status_file"
  # Fresh install, first login: the same screen also covers the first-login setup.
  if fresh_setup_expected; then
    extended=yes
    (( setup_max > limit )) && limit=$setup_max
    overlay_args=(--max-seconds "$(( limit + 5 ))")
  fi
  DEMIARCH_LOADING_STATUS=$status_file python3 "$(dirname "$(readlink -f "$0")")/loading.py" "${overlay_args[@]}" &
  pid=$!
  hold_notifications
  # 10 checks a second; the overlay may end early by itself (a key, a click, no layer shell).
  for (( i = 0; i < limit * 10; i++ )); do
    kill -0 "$pid" 2>/dev/null || { rm -f "$status_file"; exit 0; }
    if [[ $desktop_ready == no ]] && ready && startup_apps_open; then desktop_ready=yes; fi
    if [[ $desktop_ready == yes ]]; then
      if [[ $extended == no ]] || ! fresh_setup_pending; then break; fi
      show_setup_status
    elif [[ $extended == yes ]] && (( i >= timeout * 10 )) && ! fresh_setup_pending; then
      # Past the normal login timeout, the desktop never got ready, and the setup is over.
      break
    fi
    sleep 0.1
  done
  rm -f "$status_file"
  kill -USR1 "$pid" 2>/dev/null
  for (( i = 0; i < 30; i++ )); do kill -0 "$pid" 2>/dev/null || exit 0; sleep 0.1; done
  kill -TERM "$pid" 2>/dev/null; sleep 0.5; kill -KILL "$pid" 2>/dev/null
  exit 0
}

case ${1:-start} in
  start) start ;;
  off)   mkdir -p "${disable%/*}" && : > "$disable" && echo "The loading screen is off. 'loading.sh on' brings it back." ;;
  on)    rm -f "$disable" && echo "The loading screen is on." ;;
  *)     sed -n '2,8p' "$0" >&2; exit 1 ;;
esac
