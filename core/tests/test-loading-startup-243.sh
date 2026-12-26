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
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

home=$work/home
stubs=$work/stubs
mkdir -p "$stubs" "$home/.config/demiarch" "$home/.config/hypr" "$home/.local/share/applications" "$work/run"
printf '#!/bin/bash\nexit 0\n' > "$stubs/pgrep"
printf '#!/bin/bash\necho org.kde.StatusNotifierWatcher\n' > "$stubs/busctl"
cat > "$stubs/hyprctl" <<'MOCK'
#!/bin/bash
if [[ ${1:-} == clients ]]; then cat "$LOADING_CLIENTS"; fi
MOCK
# The overlay runs as "python3 <path>/loading.py": ends on SIGUSR1 (logging it), or by itself
# when asked to ("self-ends" file). loading.sh runs its matcher as "python3 - ...", which goes
# to the real python3.
real_python=$(command -v python3)
cat > "$stubs/python3" <<MOCK
#!/bin/bash
if [[ \${1:-} == - ]]; then exec "$real_python" "\$@"; fi
trap "echo usr1 >> $work/overlay; exit 0" USR1
[ -e $work/self-ends ] && exit 0
while :; do sleep 0.05; done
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

echo '[]' > "$clients"

# No startup apps: fades as soon as the desktop is ready.
rm -f "$startup"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: with no Startup Manager apps it fades as soon as the desktop is ready" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# Only startup commands, enabled: not waited for.
cat > "$startup" <<'JSON'
{"start_workspace": 3, "workspace_count": 5, "items": [
  {"id": "sync", "name": "Sync", "command": "sleep 60", "enabled": true, "workspace": "current", "kind": "command"}
]}
JSON
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: enabled Startup commands are not waited for" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# An enabled app with no window: stays up until the timeout.
cat > "$startup" <<'JSON'
{"start_workspace": 3, "workspace_count": 5, "items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "sync", "name": "Sync", "command": "sleep 60", "enabled": true, "workspace": "current", "kind": "command"}
]}
JSON
start=$(date +%s%N); run_loading 2; elapsed=$(ms_since "$start")
check "loading: an enabled Startup app with no window keeps the screen up until the timeout" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'

# Its window opens, matched by class.
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop", "initialClass": "vesktop"}]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: fades once the enabled Startup app window is open, matched by class" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# Matched by StartupWMClass when the class differs from the desktop id.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "chat", "name": "Chat", "command": "chat-wrapper --start", "enabled": true, "workspace": "current", "kind": "app", "desktop": "chat-app.desktop"}
]}
JSON
echo '[{"address": "0xa2", "pid": 1, "class": "ChatWindow", "initialClass": "ChatWindow"}]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: matches a window by the desktop entry StartupWMClass" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# A different window does not count.
echo '[{"address": "0xa3", "pid": 1, "class": "firefox", "initialClass": "firefox"}]' > "$clients"
start=$(date +%s%N); run_loading 2; elapsed=$(ms_since "$start")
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
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: matches a window by its process when the class differs" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'
kill "$sleeper" 2>/dev/null; wait "$sleeper" 2>/dev/null; sleeper=

# Two enabled apps: waits until both are open.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "chat", "name": "Chat", "command": "chat-wrapper --start", "enabled": true, "workspace": "current", "kind": "app", "desktop": "chat-app.desktop"}
]}
JSON
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop", "initialClass": "vesktop"}]' > "$clients"
start=$(date +%s%N); run_loading 2; elapsed=$(ms_since "$start")
check "loading: waits while one of two enabled Startup apps has no window" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop"}, {"address": "0xa2", "pid": 1, "class": "ChatWindow"}]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: fades once both enabled Startup apps have windows" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# A disabled app is not waited for.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": false, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: a disabled Startup app is not waited for" \
  'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

# The app opens while the screen is up.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"}
]}
JSON
( sleep 0.7; echo '[{"address": "0xa1", "pid": 1, "class": "Vesktop", "initialClass": "vesktop"}]' > "$clients" ) &
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
wait
check "loading: stays up until the Startup app window opens, then fades" \
  'grep -qx usr1 "$work/overlay" && (( elapsed >= 600 && elapsed < 3000 ))'

# The overlay ends by itself (a key or a click) while an app is still missing.
echo '[]' > "$clients"
: > "$work/self-ends"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: a key or click still ends the screen while a Startup app is missing" \
  '[[ ! -e $work/overlay ]] && (( elapsed < 1500 ))'
rm -f "$work/self-ends"

# Per-app wait_on_login toggle: enabled apps with wait_on_login=false are not waited for,
# while legacy entries (missing wait_on_login) and wait_on_login=true still block until open.
cat > "$startup" <<'JSON'
{"items": [
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: an enabled Startup app with wait_on_login=false does not block dismissal"   'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

cat > "$startup" <<'JSON'
{"items": [
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": false},
  {"id": "discord", "name": "Discord", "command": "/usr/bin/discord", "enabled": true, "workspace": "4", "kind": "app", "desktop": "chat-client.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: core-only fast dismiss when every Startup app has wait_on_login=false"   'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

cat > "$startup" <<'JSON'
{"items": [
  {"id": "vesktop", "name": "Vesktop", "command": "/usr/bin/vesktop", "enabled": true, "workspace": "3", "kind": "app", "desktop": "vesktop.desktop"},
  {"id": "steam", "name": "Steam", "command": "/usr/bin/steam", "enabled": true, "workspace": "5", "kind": "app", "desktop": "chat-client.desktop", "wait_on_login": false}
]}
JSON
echo '[]' > "$clients"
start=$(date +%s%N); run_loading 2; elapsed=$(ms_since "$start")
check "loading: legacy app without wait_on_login still blocks while wait_on_login=false app is skipped"   'grep -qx usr1 "$work/overlay" && (( elapsed >= 1900 ))'
echo '[{"address": "0xa1", "pid": 1, "class": "vesktop"}]' > "$clients"
start=$(date +%s%N); run_loading 5; elapsed=$(ms_since "$start")
check "loading: fades once the wait_on_login=true app opens even if wait_on_login=false app has no window"   'grep -qx usr1 "$work/overlay" && (( elapsed < 1500 ))'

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

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
