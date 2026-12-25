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

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
