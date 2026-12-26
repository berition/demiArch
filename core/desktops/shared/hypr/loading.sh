#!/usr/bin/env bash
# The login loading screen: the dA mark fullscreen on the wallpaper colors (loading.py, a GTK
# layer-shell overlay) while the desktop comes up. autostart.lua starts it first.
#
#   loading.sh start   show it, wait until the desktop is ready, then fade it out
#   loading.sh off     never show it again (creates ~/.config/hypr/loading.disable)
#   loading.sh on      show it at every login again
#
# Ready means: the wallpaper is set (swaybg), the bar (demiarch-bar, or Waybar before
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
set -uo pipefail

config=${XDG_CONFIG_HOME:-$HOME/.config}
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
disable=$config/hypr/loading.disable
timeout=${DEMIARCH_LOADING_TIMEOUT:-15}
uid=$(id -u)
startup_config=$config/demiarch/startup.json

ready_wallpaper() { pgrep -u "$uid" -x swaybg >/dev/null; }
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

start() {
  [[ -e $disable || ${DEMIARCH_LOADING:-1} == 0 ]] && exit 0
  command -v python3 >/dev/null || exit 0
  exec 9>"${XDG_RUNTIME_DIR:-/tmp}/demiarch-loading.$uid.lock"
  flock -n 9 || exit 0
  python3 "$(dirname "$(readlink -f "$0")")/loading.py" &
  local pid=$! i
  # 10 checks a second; the overlay may end early by itself (a key, a click, no layer shell).
  for (( i = 0; i < timeout * 10; i++ )); do
    kill -0 "$pid" 2>/dev/null || exit 0
    ready && startup_apps_open && break
    sleep 0.1
  done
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
