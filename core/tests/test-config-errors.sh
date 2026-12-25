#!/usr/bin/env bash
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Tests for Hyprland config errors as swaync notifications (demiArch #186): config-errors.sh
# checks "hyprctl configerrors" at login and after every "configreloaded" event on a mock
# Hyprland event socket, and sends new errors to a mock notify-send. Also checks that
# hyprland.lua suppresses the built-in banner and that autostart and both desktops wire the
# watcher in. No Hyprland, no swaync, no display.
#
#   core/tests/test-config-errors.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
ce=$hypr/config-errors.sh
work=$(mktemp -d)
watcher=''
server=''
cleanup() {
  [[ -n $watcher ]] && kill "$watcher" 2>/dev/null
  [[ -n $server ]] && kill "$server" 2>/dev/null
  rm -rf "$work"
}
trap cleanup EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

# ── mocks ─────────────────────────────────────────────────────────────────────────────────────
mkdir -p "$work/bin" "$work/fake" "$work/run/hypr/testsig"
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
echo "hyprctl $*" >> "$FAKE/calls"
[[ $1 == configerrors ]] || exit 0
[[ -e $FAKE/hyprctl-fails ]] && exit 1
cat "$FAKE/errors" 2>/dev/null
MOCK
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
if [[ -e $FAKE/notify-fails ]]; then echo "notify-send failed $*" >> "$FAKE/notify-log"; exit 1; fi
printf '%s\n' "$*" >> "$FAKE/notify-log"
MOCK
chmod +x "$work/bin/hyprctl" "$work/bin/notify-send"

export FAKE=$work/fake
export PATH=$work/bin:$PATH
export XDG_RUNTIME_DIR=$work/run
export HYPRLAND_INSTANCE_SIGNATURE=testsig
sock=$work/run/hypr/testsig/.socket2.sock
log=$FAKE/notify-log

reset() {
  rm -f "$FAKE"/* "$XDG_RUNTIME_DIR"/demiarch-config-errors.*
  : > "$log"
}
notifications() { grep -c . "$log" 2>/dev/null || true; }
set_errors() { printf '%b' "$1" > "$FAKE/errors"; }

# Mock event socket: accepts one client, then sends each line appended to $work/events.
: > "$work/events"
cat > "$work/server.py" <<'PY'
import os, socket, sys, time
path, events, ready = sys.argv[1], sys.argv[2], sys.argv[3]
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path)
srv.listen(1)
open(ready, "w").close()
conn, _ = srv.accept()
sent = 0
while True:
    with open(events) as f:
        lines = f.readlines()
    for line in lines[sent:]:
        if line.endswith("\n"):
            conn.sendall(line.encode())
            sent += 1
    if os.path.exists(events + ".close"):
        conn.close()
        break
    time.sleep(0.05)
PY

start_server() {
  rm -f "$sock" "$work/events.close" "$work/ready"
  : > "$work/events"
  python3 "$work/server.py" "$sock" "$work/events" "$work/ready" &
  server=$!
  local i
  for (( i = 0; i < 100; i++ )); do [[ -e $work/ready ]] && break; sleep 0.05; done
}
emit() { printf '%s\n' "$1" >> "$work/events"; }
# wait_for COMMAND: up to 5 seconds for COMMAND to succeed.
wait_for() {
  local i
  for (( i = 0; i < 100; i++ )); do eval "$1" && return 0; sleep 0.05; done
  return 1
}
stop_watcher() {
  [[ -n $watcher ]] && kill "$watcher" 2>/dev/null
  [[ -n $watcher ]] && wait "$watcher" 2>/dev/null
  watcher=''
  [[ -n $server ]] && kill "$server" 2>/dev/null
  server=''
}

# ── wiring ────────────────────────────────────────────────────────────────────────────────────
wired() {
  local d
  [[ -x $ce ]] || return 1
  grep -q 'hl.config({ debug = { suppress_errors = true } })' "$hypr/hyprland.lua" || return 1
  # suppress_errors comes before any layer is loaded.
  (( $(grep -n 'suppress_errors' "$hypr/hyprland.lua" | cut -d: -f1) < $(grep -n '^require' "$hypr/hyprland.lua" | head -1 | cut -d: -f1) )) || return 1
  grep -q 'config-errors.sh watch' "$hypr/autostart.lua" || return 1
  # Started after swaync, inside hyprland.start.
  (( $(grep -n 'notifications.sh start' "$hypr/autostart.lua" | cut -d: -f1) < $(grep -n 'config-errors.sh watch' "$hypr/autostart.lua" | cut -d: -f1) )) || return 1
  for d in floating tiling; do
    grep -q 'shared/hypr/config-errors.sh:hypr/config-errors.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
}
check "wired: banner suppressed before the layers load, autostart starts the watcher after swaync, both desktops link it" wired

# ── check ─────────────────────────────────────────────────────────────────────────────────────
reset; set_errors ''
"$ce" check
check "check: no errors, no notification" '[[ $(notifications) == 0 ]]'
check "check: asks hyprctl for configerrors" 'grep -qx "hyprctl configerrors" "$FAKE/calls"'

reset; set_errors 'no errors\n'
"$ce" check
check "check: \"no errors\" text, no notification" '[[ $(notifications) == 0 ]]'

reset; set_errors '\n\n   \n'
"$ce" check
check "check: blank output, no notification" '[[ $(notifications) == 0 ]]'

reset; set_errors 'config error in ~/.config/hypr/binds.lua: unknown key\n'
"$ce" check
check "check: errors are sent with notify-send as demiArch" '[[ $(notifications) == 1 ]] && grep -q -- "-a demiArch" "$log" && grep -q "Hyprland config error" "$log" && grep -q "unknown key" "$log"'

reset; set_errors 'bad value <x> & "y"\n'
"$ce" check
check "check: markup characters in errors are escaped" 'grep -q "bad value &lt;x&gt; &amp; \"y\"" "$log"'

reset; set_errors 'oops\n'; touch "$FAKE/hyprctl-fails"
"$ce" check
check "check: hyprctl failing sends nothing" '[[ $(notifications) == 0 ]]'

reset; set_errors 'oops\n'
"$ce" bogus 2>/dev/null; rc=$?
check "unknown command exits 2" '[[ $rc == 2 ]]'

# ── watch ─────────────────────────────────────────────────────────────────────────────────────
reset; set_errors 'login error in input.lua\n'
start_server
"$ce" watch & watcher=$!
check "watch: checks once at login and notifies" 'wait_for "[[ \$(notifications) == 1 ]]" && grep -q "login error" "$log"'

emit 'workspace>>2'
emit 'activewindow>>kitty,term'
sleep 0.4
check "watch: other events do not check again" '[[ $(grep -c "configerrors" "$FAKE/calls") == 1 ]]'

emit 'configreloaded>>'
sleep 0.5
check "watch: reload with the same errors does not notify again" '[[ $(grep -c "configerrors" "$FAKE/calls") == 2 && $(notifications) == 1 ]]'

set_errors 'new error in rules.lua\n'
emit 'configreloaded>>'
check "watch: reload with different errors notifies" 'wait_for "[[ \$(notifications) == 2 ]]" && grep -q "new error in rules.lua" "$log"'

set_errors ''
emit 'configreloaded>>'
sleep 0.5
check "watch: reload with the errors fixed sends nothing" '[[ $(notifications) == 2 ]]'

set_errors 'new error in rules.lua\n'
emit 'configreloaded>>'
check "watch: the same errors coming back after a fix notify again" 'wait_for "[[ \$(notifications) == 3 ]]"'

# A second watcher in the same session exits and leaves the first one alone.
"$ce" watch; rc=$?
check "watch: a second watcher exits at once (lock held)" '[[ $rc == 0 ]] && kill -0 "$watcher" 2>/dev/null'

touch "$work/events.close"
check "watch: ends when Hyprland closes the event socket" 'wait_for "! kill -0 $watcher 2>/dev/null"'
stop_watcher

reset; set_errors ''
start_server
"$ce" watch & watcher=$!
wait_for "grep -q configerrors $FAKE/calls 2>/dev/null"
set_errors 'error after a clean login\n'
emit 'configreloaded>>'
check "watch: clean login, then a reload with errors notifies" 'wait_for "[[ \$(notifications) == 1 ]]" && grep -q "error after a clean login" "$log"'
stop_watcher

# No signature in the environment: the newest instance socket is used.
reset; set_errors 'found without signature\n'
start_server
HYPRLAND_INSTANCE_SIGNATURE='' "$ce" watch & watcher=$!
check "watch: finds the event socket without HYPRLAND_INSTANCE_SIGNATURE" 'wait_for "[[ \$(notifications) == 1 ]]"'
stop_watcher

reset
rm -f "$sock"
rc=0; DEMIARCH_CONFIG_ERRORS_SOCKET_WAIT=1 timeout 10 "$ce" watch || rc=$?
check "watch: no event socket, exits quietly" "[[ $rc == 0 && $(notifications) == 0 ]]"

echo "$passed passed, $failed failed"
(( failed == 0 ))
