#!/usr/bin/env bash
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# shellcheck disable=SC2034  # variables are read inside the eval checks
# Login loading screen waits for Startup Manager apps (demiArch #243): once the desktop is
# ready, loading.sh keeps the screen up until every enabled Startup Manager app has a window,
# matched in "hyprctl clients" by window class or by the window process. Startup commands and
# disabled apps are not waited for, and the timeout still ends the screen. Mock pgrep, busctl,
# hyprctl and the overlay (python3) in a temporary HOME. No Hyprland, no display.
#
#   core/tests/test-loading-startup-243.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
loading=$repo/desktops/shared/hypr/loading.sh
work=$(mktemp -d)
sleeper=
trap 'rm -rf "$work"; [[ -n $sleeper ]] && kill "$sleeper" 2>/dev/null' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() {
  if eval "$2"; then pass_ "$1"; timing_detail=; else
    fail_ "$1"
    [[ -n $timing_detail ]] && printf '     %s\n' "$timing_detail"
    timing_detail=
  fi
}

home=$work/home
stubs=$work/stubs
mkdir -p "$stubs" "$home/.config/demiarch" "$home/.config/hypr" "$home/.local/share/applications" "$work/run"
cat > "$stubs/pgrep" <<'MOCK'
#!/bin/bash
# Default: every process counts as running. With $WORK/procs present, only the process names
# listed there (one per line) run, matched the way pgrep -x / -f would.
[ -e "$WORK/procs" ] || exit 0
pattern=${!#}
exact=0
for a in "$@"; do [ "$a" = -x ] && exact=1; done
while IFS= read -r name; do
  [ -n "$name" ] || continue
  if [ $exact = 1 ]; then
    [ "$name" = "$pattern" ] && exit 0
  else
    [[ $name =~ $pattern ]] && exit 0
  fi
done < "$WORK/procs"
exit 1
MOCK
cat > "$stubs/busctl" <<'MOCK'
#!/bin/bash
# Default: the tray watcher is on the bus. With $WORK/bus present, its lines are the bus names.
if [ -e "$WORK/bus" ]; then cat "$WORK/bus"; else echo org.kde.StatusNotifierWatcher; fi
MOCK
cat > "$stubs/hyprctl" <<'MOCK'
#!/bin/bash
if [[ ${1:-} == clients ]]; then cat "$LOADING_CLIENTS"; fi
if [[ ${1:-} == plugin && ${2:-} == list && -e $WORK/plugins ]]; then cat "$WORK/plugins"; fi
MOCK
# The overlay runs as "python3 <path>/loading.py": ends on SIGUSR1 (logging it), or by itself
# when asked to ("self-ends" file). loading.sh runs its matcher as "python3 - ...", which goes
# to the real python3.
REAL_PYTHON=$(command -v python3)
WORK=$work
export REAL_PYTHON WORK
cat > "$stubs/python3" <<'MOCK'
#!/bin/bash
if [[ ${1:-} == - ]]; then exec "$REAL_PYTHON" "$@"; fi
echo "args $*" >> "$WORK/overlay-starts"
trap "echo usr1 >> "$WORK/overlay"; exit 0" USR1
[ -e "$WORK/self-ends" ] && exit 0
# Record every status text loading.sh writes for this overlay.
( while :; do cat "${DEMIARCH_LOADING_STATUS:-/nonexistent}" 2>/dev/null >> "$WORK/status-seen"; sleep 0.05; done ) &
watcher=$!
trap "kill $watcher 2>/dev/null; echo usr1 >> "$WORK/overlay"; exit 0" USR1
while :; do sleep 0.05; done
MOCK
cat > "$stubs/swaync-client" <<'MOCK'
#!/bin/bash
# Test stub: never talk to a real swaync from the loading screen's notification hold (#358).
exit 0
MOCK
chmod +x "$stubs"/*

cat > "$home/.local/share/applications/vesktop.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Vesktop
Exec=/usr/bin/vesktop %U
StartupWMClass=vesktop
DESKTOP
cat > "$home/.local/share/applications/chat-app.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Chat
Exec=chat-wrapper --start
StartupWMClass=ChatWindow
DESKTOP

startup=$home/.config/demiarch/startup.json
clients=$work/clients.json
export LOADING_CLIENTS=$clients

run_loading() {  # run_loading SECONDS
  rm -f "$work/overlay"
  HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state XDG_DATA_HOME=$home/.local/share \
    XDG_DATA_DIRS=/usr/local/share:/usr/share XDG_RUNTIME_DIR=$work/run DEMIARCH_LOADING_TIMEOUT=$1 \
    PATH=$stubs:$PATH timeout 20 bash "$loading"
}
ms_since() { echo $(( ($(date +%s%N) - $1) / 1000000 )); }

# Bounded polling for the overlay state. elapsed is the time until that state, or until the deadline.
timing_detail=
overlay_text() { if [[ -e $work/overlay ]]; then tr '\n' ' ' < "$work/overlay"; else printf '<absent>'; fi; }
poll_overlay() {  # poll_overlay DEADLINE_MS WANT(usr1|gone|exit)
  local deadline=$1 want=$2
  while :; do
    elapsed=$(ms_since "$start")
    case $want in
      usr1) grep -qx usr1 "$work/overlay" 2>/dev/null && return 0 ;;
      gone) [[ ! -e $work/overlay ]] && ! kill -0 "$loading_pid" 2>/dev/null && return 0 ;;
      exit) kill -0 "$loading_pid" 2>/dev/null || return 0 ;;
    esac
    (( elapsed >= deadline )) && return 1
    sleep 0.05
  done
}
start_loading() {  # start_loading SECONDS
  rm -f "$work/overlay"
  HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state XDG_DATA_HOME=$home/.local/share \
    XDG_DATA_DIRS=/usr/local/share:/usr/share XDG_RUNTIME_DIR=$work/run DEMIARCH_LOADING_TIMEOUT=$1 \
    PATH=$stubs:$PATH timeout 20 bash "$loading" &
  loading_pid=$!
}
start_loading_session() {  # start_loading_session SECONDS [extra env...]
  local t=$1; shift
  rm -f "$work/overlay"
  env HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state XDG_DATA_HOME=$home/.local/share \
    XDG_DATA_DIRS=/usr/local/share:/usr/share XDG_RUNTIME_DIR=$work/run DEMIARCH_LOADING_TIMEOUT=$t \
    HYPRLAND_INSTANCE_SIGNATURE=$sig PATH=$stubs:$PATH "$@" timeout 40 bash "$loading" &
  loading_pid=$!
}
finish_loading() { wait "$loading_pid" 2>/dev/null || true; }

echo '[]' > "$clients"

# No startup apps: fades as soon as the desktop is ready.
rm -f "$startup"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: with no Startup Manager apps it fades as soon as the desktop is ready" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# Only startup commands, enabled: not waited for.
cat > "$startup" <<'JSON'
{"start_workspace": 3, "workspace_count": 5, "items": [
  {"id": "sync", "name": "Sync", "command": "sleep 60", "enabled": true, "workspace": "current", "kind": "command"}
]}
JSON
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: enabled Startup commands are not waited for" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# An enabled app with no window: stays up until the timeout.
cat > "$startup" <<'JSON'
{"start_workspace": 3, "workspace_count": 5, "items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "sync", "name": "Sync", "command": "sleep 60", "enabled": true, "workspace": "current", "kind": "command"}
]}
JSON
start=$(date +%s%N); start_loading 2
poll_overlay 8000 usr1 || true
finish_loading
timing_detail="expected state only after waiting for the timeout (>= 1900 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "loading: an enabled Startup app with no window keeps the screen up until the timeout" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'

# Its window opens, matched by class.
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop", "initialClass": "vesktop"}]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: fades once the enabled Startup app window is open, matched by class" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# Matched by StartupWMClass when the class differs from the desktop id.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "chat", "name": "Chat", "command": "chat-wrapper --start", "enabled": true, "workspace": "current", "kind": "app", "desktop": "chat-app.desktop"}
]}
JSON
echo '[{"address": "0xa2", "pid": 1, "class": "ChatWindow", "initialClass": "ChatWindow"}]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: matches a window by the desktop entry StartupWMClass" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# A different window does not count.
echo '[{"address": "0xa3", "pid": 1, "class": "firefox", "initialClass": "firefox"}]' > "$clients"
start=$(date +%s%N); start_loading 2
poll_overlay 8000 usr1 || true
finish_loading
timing_detail="expected state only after waiting for the timeout (>= 1900 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "loading: another app's window does not count as the Startup app" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'

# Matched by the window process when the class matches nothing.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"}
]}
JSON
bash -c 'exec -a /usr/bin/vesktop sleep 60' &
sleeper=$!
sleep 0.2
printf '[{"address": "0xa4", "pid": %s, "class": "electron-child", "initialClass": "electron-child"}]\n' "$sleeper" > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: matches a window by its process when the class differs" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'
kill "$sleeper" 2>/dev/null; wait "$sleeper" 2>/dev/null; sleeper=

# Two enabled apps: waits until both are open.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "chat", "name": "Chat", "command": "chat-wrapper --start", "enabled": true, "workspace": "current", "kind": "app", "desktop": "chat-app.desktop"}
]}
JSON
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop", "initialClass": "vesktop"}]' > "$clients"
start=$(date +%s%N); start_loading 2
poll_overlay 8000 usr1 || true
finish_loading
timing_detail="expected state only after waiting for the timeout (>= 1900 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "loading: waits while one of two enabled Startup apps has no window" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop"}, {"address": "0xa2", "pid": 1, "class": "ChatWindow"}]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: fades once both enabled Startup apps have windows" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# A disabled app is not waited for.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": false, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: a disabled Startup app is not waited for" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# The app opens while the screen is up.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"}
]}
JSON
( sleep 0.7; echo '[{"address": "0xa1", "pid": 1, "class": "Vesktop", "initialClass": "vesktop"}]' > "$clients" ) &
start=$(date +%s%N); start_loading 5
poll_overlay 4500 usr1 || true
finish_loading
timing_detail="expected state after the window opens (>= 600 ms) and before 4500 ms; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4500 ms"
wait
check "loading: stays up until the Startup app window opens, then fades" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 600 && elapsed < 4500 ))'

# The overlay ends by itself (a key or a click) while an app is still missing.
echo '[]' > "$clients"
: > "$work/self-ends"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 gone || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: a key or click still ends the screen while a Startup app is missing" \
  '[[ ! -e $work/overlay ]] && (( elapsed < 4000 ))'
rm -f "$work/self-ends"

# Per-app wait_on_login toggle: enabled apps with wait_on_login=false are not waited for,
# while legacy entries (missing wait_on_login) and wait_on_login=true still block until open.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: an enabled Startup app with wait_on_login=false does not block dismissal"   'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

cat > "$startup" <<'JSON'
{"items": [
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": false},
  {"id": "discord", "name": "Discord", "command": "/usr/bin/discord", "enabled": true, "workspace": "4", "kind": "app", "desktop": "chat-client.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: core-only fast dismiss when every Startup app has wait_on_login=false"   'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "chat-client.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); start_loading 2
poll_overlay 8000 usr1 || true
finish_loading
timing_detail="expected state only after waiting for the timeout (>= 1900 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "loading: legacy app without wait_on_login still blocks while wait_on_login=false app is skipped"   'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop"}]' > "$clients"
start=$(date +%s%N); start_loading 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "loading: fades once the wait_on_login=true app opens even if wait_on_login=false app has no window"   'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# loading.py: matugen palette loading, CSS/indicator widgets, and headless Xvfb preview render
# with zero Gtk-CRITICAL / Gdk-CRITICAL warnings.
loading_py=$repo/desktops/shared/hypr/loading.py
mkdir -p "$work/palette/waybar"
cat > "$work/palette/waybar/colors.css" <<'CSS'
@define-color surface #101116;
@define-color container #1d1e26;
@define-color primary #88c0d0;
@define-color tertiary #d08770;
@define-color text #eceff4;
@define-color muted #9aa0ad;
CSS

check "loading.py: parses matugen colors.css tokens and builds themed CSS with safe fallback"   'python3 - "$loading_py" "$work/palette/waybar/colors.css" "$work/nonexistent.css" <<'"'"'PY'"'"'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("loading_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
pal = mod.hex_colors(sys.argv[2])
assert pal["surface"] == "#101116"
assert pal["container"] == "#1d1e26"
assert pal["primary"] == "#88c0d0"
assert pal["tertiary"] == "#d08770"
assert pal["text"] == "#eceff4"
assert pal["muted"] == "#9aa0ad"
css = mod.build_css(pal)
assert "@define-color primary #88c0d0;" in css
assert ".demiarch-loading-progress progress" in css
assert ".demiarch-loading-spinner" in css
assert ".demiarch-loading-status" in css
fallback = mod.hex_colors(sys.argv[3])
assert fallback == mod.DEFAULT_HEX_PALETTE
pb = mod._rasterize_mark_pixbuf(96, pal["primary"])
assert pb.get_width() > 0 and pb.get_height() == 96
PY'

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a -s "-screen 0 1280x720x24" bash -c '
    export XDG_CONFIG_HOME="$1"
    python3 "$2" --preview 2>"$3" &
    pid=$!
    sleep 0.6
    kill -USR1 "$pid" 2>/dev/null || true
    wait "$pid"
  ' _ "$work/palette" "$loading_py" "$work/loading-xvfb.err"
  xvfb_rc=$?
  check "loading.py: Xvfb --preview renders cleanly and exits on SIGUSR1 without GTK criticals"     '[[ $xvfb_rc == 0 ]] && ! grep -qE "Gtk-CRITICAL|Gdk-CRITICAL|Traceback|TypeError" "$work/loading-xvfb.err"'
fi

# loading.py: the pointer is hidden on every overlay window while the loading screen is shown (#446).
check "loading.py: blank cursor prefers the 'none' name, falls back to BLANK_CURSOR, and tolerates no display"   'python3 - "$loading_py" <<'"'"'PY'"'"'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("loading_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Gdk = mod.Gdk

class Display:
    pass

class Cursor:
    def __init__(self, kind):
        self.kind = kind

none_cursor, blank_cursor = Cursor("none"), Cursor("blank")
calls = []

def patch(new_from_name, new_for_display):
    Gdk.Cursor.new_from_name = staticmethod(new_from_name)
    Gdk.Cursor.new_for_display = staticmethod(new_for_display)

def by_name_ok(display, name):
    calls.append(("name", name))
    return none_cursor

def by_name_null(display, name):
    calls.append(("name", name))
    raise TypeError("constructor returned NULL")

def by_name_none(display, name):
    calls.append(("name", name))
    return None

def for_display_ok(display, kind):
    calls.append(("type", kind))
    return blank_cursor

def for_display_fail(display, kind):
    calls.append(("type", kind))
    raise TypeError("constructor returned NULL")

assert mod.blank_cursor(None) is None
patch(by_name_ok, for_display_ok)
assert mod.blank_cursor(Display()) is none_cursor
assert calls == [("name", "none")], calls
for missing in (by_name_null, by_name_none):
    calls.clear()
    patch(missing, for_display_ok)
    assert mod.blank_cursor(Display()) is blank_cursor
    assert calls == [("name", "none"), ("type", Gdk.CursorType.BLANK_CURSOR)], calls
patch(by_name_null, for_display_fail)
assert mod.blank_cursor(Display()) is None

# hide_overlay_cursor never raises for missing widgets, unrealized windows, or cursor failures.
mod.hide_overlay_cursor(None)
class Unrealized:
    def get_window(self):
        return None
mod.hide_overlay_cursor(Unrealized())
class Broken:
    def get_window(self):
        raise RuntimeError("no window")
mod.hide_overlay_cursor(Broken())
PY'

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  timeout 90 xvfb-run -a -s "-screen 0 1280x720x24" python3 - "$loading_py" >"$work/loading-cursor.out" 2>"$work/loading-cursor.err" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("loading_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Gdk, Gtk = mod.Gdk, mod.Gtk

def is_blank(window):
    gdk_window = window.get_window()
    cursor = gdk_window.get_cursor() if gdk_window is not None else None
    return cursor is not None and cursor.get_cursor_type() == Gdk.CursorType.BLANK_CURSOR

def descendants(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)

# Several overlay windows, as with one layer-shell window per monitor.
for index in range(3):
    mod.open_window(index, layer_shell=False)
assert len(mod.windows) == 3, len(mod.windows)
for window in mod.windows:
    assert window.get_realized(), "overlay window not realized"
    assert is_blank(window), "overlay window cursor is not blank"
    top = window.get_window()
    # Child widgets draw on the top-level Gdk.Window, so they show the same hidden cursor.
    for widget in descendants(window):
        assert widget.get_window() == top, type(widget).__name__

# A window realized after it was opened gets the hidden cursor from the "realize" handler.
late = Gtk.Window()
late.connect("realize", mod.hide_overlay_cursor)
assert late.get_window() is None
late.realize()
assert is_blank(late), "cursor not hidden when the window was realized later"

# Fallback: the "none" cursor name is unavailable.
def unavailable(display, name):
    raise TypeError("constructor returned NULL")
Gdk.Cursor.new_from_name = staticmethod(unavailable)
mod.open_window(0, layer_shell=False)
assert is_blank(mod.windows[-1]), "BLANK_CURSOR fallback did not hide the cursor"

# No cursor can be created: the overlay still opens.
Gdk.Cursor.new_for_display = staticmethod(unavailable)
mod.open_window(0, layer_shell=False)
assert mod.windows[-1].get_realized()
assert mod.windows[-1].get_window().get_cursor() is None
print("cursor checks ok")
PY
  cursor_rc=$?
  check "loading.py: Xvfb overlay windows hide the pointer, including later realize and BLANK_CURSOR fallback"     '[[ $cursor_rc == 0 ]] && grep -q "cursor checks ok" "$work/loading-cursor.out" && ! grep -qE "Gtk-CRITICAL|Gdk-CRITICAL|Traceback|TypeError" "$work/loading-cursor.err"'
fi


# ── One continuous loading screen on the first login of a fresh install ─────────────────────────
# loading.sh keeps the same overlay up while first-login.sh does its setup, and changes the status
# text in place. first-login.sh is simulated by its marker files and its lock.
rm -f "$startup"
state_dir=$home/.local/state/demiarch
mkdir -p "$state_dir"
uid=$(id -u)
fl_lock=$state_dir/first-login.lock
fl_started=$work/run/demiarch-first-login.$uid.started
fl_phase=$work/run/demiarch-first-login.$uid.phase
fl_ended=$work/run/demiarch-first-login.$uid.ended
sig=test-session-1
reset_first_login() {
  rm -f "$state_dir"/first-login-* "$fl_started" "$fl_phase" "$fl_ended" "$work/status-seen" "$work/overlay-starts"
  : > "$state_dir/first-login-fresh"
}
run_loading_session() {  # run_loading_session SECONDS [extra env...]
  local t=$1; shift
  rm -f "$work/overlay"
  env HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state XDG_DATA_HOME=$home/.local/share \
    XDG_DATA_DIRS=/usr/local/share:/usr/share XDG_RUNTIME_DIR=$work/run DEMIARCH_LOADING_TIMEOUT=$t \
    HYPRLAND_INSTANCE_SIGNATURE=$sig PATH=$stubs:$PATH "$@" timeout 40 bash "$loading"
}
starts() { grep -c '^args' "$work/overlay-starts" 2>/dev/null || echo 0; }
hold_lock() {  # hold_lock SECONDS: first-login.sh holding its lock
  ( exec 8>"$fl_lock"; flock 8; sleep "$1" ) &
  holder=$!
  sleep 0.2
}

# Fresh install, first-login.sh not started yet when the desktop is ready: stays up.
reset_first_login
( sleep 1.5; hold_lock 1.5; printf '%s\n' "$sig" > "$fl_started"
  wait "$holder"; printf '%s\n' "$sig" > "$fl_ended" ) &
sim=$!
start=$(date +%s%N); start_loading_session 5
poll_overlay 6000 usr1 || true
finish_loading
wait "$sim"
timing_detail="expected state after the setup ends (>= 2800 ms) and before 6000 ms; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 6000 ms"
check "fresh first login: stays up while the first-login setup has not started yet, ends when it ends" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 2800 && elapsed < 6000 )) && [[ $(starts) == 1 ]]'
check "fresh first login: status text changes in place to Setting up" \
  'grep -qx "Loading session" "$work/status-seen" && grep -qx "Setting up" "$work/status-seen"'
check "fresh first login: the overlay gets a longer hard limit than 20 seconds" \
  'grep -q -- "--max-seconds 305" "$work/overlay-starts"'

# The setup's own step text is shown.
reset_first_login
( sleep 0.5; printf '%s\n' "$sig" > "$fl_started"; hold_lock 2
  printf '%s\n%s\n' "$sig" "Building Hyprland plugins" > "$fl_phase"; wait "$holder"
  printf '%s\n' "$sig" > "$fl_ended" ) &
sim=$!
start=$(date +%s%N); start_loading_session 5
poll_overlay 8000 usr1 || true
finish_loading
wait "$sim"
timing_detail="expected state after the setup has run (>= 2300 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "fresh first login: shows Building Hyprland plugins while the plugins build, one overlay only" \
  'grep -qx "Building Hyprland plugins" "$work/status-seen" && (( elapsed >= 2300 )) && [[ $(starts) == 1 ]]'

# Esc / key / click: the overlay ends by itself; loading.sh returns and the setup keeps running.
reset_first_login
printf '%s\n' "$sig" > "$fl_started"
hold_lock 6
: > "$work/self-ends"
start=$(date +%s%N); start_loading_session 5
poll_overlay 4000 exit || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "fresh first login: Esc, a key or a click still dismisses the screen at once" \
  '(( elapsed < 4000 ))'
check "fresh first login: after a dismiss the first-login setup is still running" \
  'kill -0 "$holder" 2>/dev/null && [[ ! -e $fl_ended ]]'
rm -f "$work/self-ends"
wait "$holder"

# The setup is killed without reporting its end: the released lock ends the wait.
reset_first_login
printf '%s\n' "$sig" > "$fl_started"
hold_lock 1
start=$(date +%s%N); start_loading_session 5
poll_overlay 4500 usr1 || true
finish_loading
wait "$holder"
timing_detail="expected state after the lock is released (>= 900 ms) and before 4500 ms; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4500 ms"
check "fresh first login: a setup that stops without reporting still lets the screen end" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 900 && elapsed < 4500 ))'

# Hard cap while the setup never ends.
reset_first_login
printf '%s\n' "$sig" > "$fl_started"
hold_lock 8
start=$(date +%s%N); start_loading_session 5 DEMIARCH_FIRST_LOGIN_SCREEN_MAX=3
poll_overlay 7000 usr1 || true
finish_loading
timing_detail="expected screen ends at the SCREEN_MAX cap, before the 8 s lock; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 7000 ms"
check "fresh first login: DEMIARCH_FIRST_LOGIN_SCREEN_MAX caps how long the screen waits" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 2900 && elapsed < 7000 ))'
wait "$holder"

# Normal logins close quickly and keep the normal 20 second hard limit.
reset_first_login
: > "$state_dir/first-login-done"
start=$(date +%s%N); start_loading_session 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "later login on a fresh install (setup done): closes as soon as the desktop is ready" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 )) && ! grep -q -- "--max-seconds" "$work/overlay-starts"'

reset_first_login
rm -f "$state_dir/first-login-fresh"
start=$(date +%s%N); start_loading_session 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "existing install without the fresh marker: does not wait for the first-login setup" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

reset_first_login
printf '%s\n' older-session > "$fl_started"
printf '%s\n' "$sig" > "$fl_ended"
start=$(date +%s%N); start_loading_session 5
poll_overlay 4000 usr1 || true
finish_loading
timing_detail="expected state before 4000 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 4000 ms"
check "fresh first login: once the setup reported its end, the screen closes quickly" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 4000 ))'

# Files left by an earlier Hyprland session are ignored: still waits for this session's setup.
reset_first_login
printf '%s\n' older-session > "$fl_ended"
printf '%s\n' older-session > "$fl_started"
( sleep 1.5; printf '%s\n' "$sig" > "$fl_started"; hold_lock 1; wait "$holder"; printf '%s\n' "$sig" > "$fl_ended" ) &
sim=$!
start=$(date +%s%N); start_loading_session 5
poll_overlay 8000 usr1 || true
finish_loading
wait "$sim"
timing_detail="expected state after the setup has run (>= 2300 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
check "fresh first login: progress files from an earlier session do not end the screen early" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 2300 ))'
rm -f "$state_dir"/first-login-*

# ── ready() checks: none of them may hold the screen for the whole timeout ─────────────────────
# The stubs above answer "running" for everything; here pgrep, busctl and hyprctl answer from
# $WORK/procs, $WORK/bus and $WORK/plugins, so each ready() condition can be missing on its own.
rm -f "$startup"
state_dir=$home/.local/state/demiarch
mkdir -p "$state_dir"
rm -f "$state_dir"/first-login-*
echo '[]' > "$clients"
all_ready() {
  printf '%s\n' swaybg 'python3 /home/user/.config/hypr/demiarch-bar.py run' swaync > "$WORK/procs"
  printf '%s\n' org.freedesktop.DBus org.kde.StatusNotifierWatcher > "$WORK/bus"
  rm -f "$WORK/plugins" "$state_dir/plugins-built" "$state_dir/plugins-skip"
}
# expect_quick NAME / expect_timeout NAME: run with a 2 second timeout.
expect_quick() {
  local start elapsed
  start=$(date +%s%N); start_loading 2
  poll_overlay 1900 usr1 || true
  finish_loading
  timing_detail="expected state before 1900 ms, without waiting out the timeout; saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 1900 ms"
  check "$1" 'grep -qx usr1 "$work/overlay" && (( elapsed < 1900 ))'
}
expect_timeout() {
  local start elapsed
  start=$(date +%s%N); start_loading 2
  poll_overlay 8000 usr1 || true
  finish_loading
  timing_detail="expected state only after waiting for the timeout (>= 1900 ms); saw overlay=$(overlay_text); elapsed ${elapsed} ms; deadline 8000 ms"
  check "$1" 'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'
}

all_ready
expect_quick "ready: swaybg wallpaper, bar, swaync and tray up: fades at once"

all_ready
sed -i 's/^swaybg$/mpvpaper/' "$WORK/procs"
expect_quick "ready: an animated wallpaper (mpvpaper, no swaybg) counts as the wallpaper being up"

all_ready
sed -i '/^swaybg$/d' "$WORK/procs"
expect_timeout "ready: no wallpaper renderer at all keeps the screen up until the timeout"

all_ready
: > "$home/.config/hypr/bar.hide"
expect_quick "ready: a bar started hidden (bar.hide) still runs, so it counts as ready"
rm -f "$home/.config/hypr/bar.hide"

all_ready
sed -i '/demiarch-bar/d' "$WORK/procs"
echo waybar >> "$WORK/procs"
expect_quick "ready: a session still running Waybar counts as the bar being up"

all_ready
sed -i '/demiarch-bar/d' "$WORK/procs"
expect_timeout "ready: no bar keeps the screen up until the timeout"

all_ready
sed -i '/^swaync$/d' "$WORK/procs"
expect_timeout "ready: no swaync keeps the screen up until the timeout"

all_ready
printf '%s\n' org.freedesktop.DBus > "$WORK/bus"
expect_timeout "ready: no StatusNotifierWatcher on the bus keeps the screen up until the timeout"

# Plugins: nothing writes plugins-built any more (converge only removes it), so plugins are not
# waited for. A leftover marker waits for a loaded plugin, unless plugins-skip is set.
all_ready
: > "$WORK/plugins"
expect_quick "ready: without plugins-built, no loaded plugin is needed"

all_ready
: > "$state_dir/plugins-built"
printf '%s\n' 'Plugin hyprbars:' 'Plugin dynamic-cursors:' > "$WORK/plugins"
expect_quick "ready: a leftover plugins-built with loaded plugins fades at once"

all_ready
: > "$state_dir/plugins-built"
: > "$state_dir/plugins-skip"
: > "$WORK/plugins"
expect_quick "ready: plugins-skip means plugins are not waited for"

all_ready
: > "$state_dir/plugins-built"
: > "$WORK/plugins"
expect_timeout "ready: a leftover plugins-built with no plugin loaded waits until the timeout"
rm -f "$state_dir/plugins-built" "$state_dir/plugins-skip" "$WORK/plugins"

# Every enabled Startup app with Wait on login off, and an animated wallpaper: the screen ends as
# soon as the desktop is ready, without any app window.
all_ready
sed -i 's/^swaybg$/mpvpaper/' "$WORK/procs"
cat > "$startup" <<'JSON'
{"items": [
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "steam.desktop", "wait_on_login": false},
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": false},
  {"id": "sync", "name": "Sync", "command": "sleep 60", "enabled": true, "workspace": "current", "kind": "command", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
expect_quick "ready: video wallpaper and every Startup app with wait_on_login=false fade at once, no app window needed"

# The same apps with Wait on login left on (the default) still wait for their windows.
sed -i 's/"wait_on_login": false/"wait_on_login": true/' "$startup"
expect_timeout "ready: video wallpaper with Startup apps waiting on login still waits for their windows"
rm -f "$startup"

# End to end: turning Wait on login off writes wait_on_login false, and loading.sh then does not
# wait for that app.
startup_sh=$repo/desktops/shared/hypr/startup.sh
cat > "$startup" <<'JSON'
{"start_workspace": 1, "workspace_count": 5, "items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": true}
]}
JSON
HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state bash "$startup_sh" wait-on-login vesktop off >/dev/null 2>&1
check "wait-on-login: startup.sh wait-on-login off writes wait_on_login false" \
  'jq -e ".items[] | select(.id == \"vesktop\") | .wait_on_login == false" "$startup" >/dev/null'
expect_quick "wait-on-login: after turning it off, loading.sh does not wait for the app window"
rm -f "$startup" "$WORK/procs" "$WORK/bus"

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
