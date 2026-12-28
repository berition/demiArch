#!/usr/bin/env bash
# Desktop notification pop-ups wait until the login loading screen is gone (demiArch #358).
# While loading.sh shows the screen, swaync pop-ups are held back with a swaync inhibitor
# (swaync-client --inhibitor-add demiarch-loading), never by changing Do Not Disturb, so the
# user's DND state is untouched. The inhibitor is removed when the screen ends: desktop ready,
# timeout, the overlay ending by itself (Esc, a key, a click), loading.sh stopped by a signal,
# or loading.sh killed outright. swaync starts after loading.sh, so the inhibitor is added once
# swaync answers. Mock pgrep, busctl, hyprctl, swaync-client and the overlay (python3) in a
# temporary HOME. No Hyprland, no display, no real swaync.
#
#   core/tests/test-defer-notifications-358.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
loading=$repo/desktops/shared/hypr/loading.sh
work=$(mktemp -d)
background=()
cleanup() {
  local p
  for p in "${background[@]}"; do kill -KILL "$p" 2>/dev/null; done
  pkill -KILL -f "$work" 2>/dev/null
  rm -rf "$work"
}
trap cleanup EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

home=$work/home
stubs=$work/stubs
mkdir -p "$stubs" "$home/.config/demiarch" "$home/.config/hypr" "$work/run"
WORK=$work
export WORK
uid=$(id -u)
marker=$work/run/demiarch-loading.$uid.notifications

cat > "$stubs/pgrep" <<'MOCK'
#!/bin/bash
# $WORK/not-ready: the desktop is not ready. swaync runs unless $WORK/swaync-down exists.
pattern=${!#}
exact=0
for a in "$@"; do [ "$a" = -x ] && exact=1; done
if [ $exact = 1 ] && [ "$pattern" = swaync ]; then
  [ -e "$WORK/swaync-down" ] && exit 1
  exit 0
fi
[ -e "$WORK/not-ready" ] && exit 1
exit 0
MOCK
cat > "$stubs/busctl" <<'MOCK'
#!/bin/bash
[ -e "$WORK/not-ready" ] || echo org.kde.StatusNotifierWatcher
MOCK
printf '#!/bin/bash\nexit 0\n' > "$stubs/hyprctl"
cat > "$stubs/swaync-client" <<'MOCK'
#!/bin/bash
# Records calls; keeps the inhibitor set and the DND state in $WORK. Like the real client it
# would wait for swaync, so calls without --skip-wait while swaync is down are recorded as waits.
skip=0
for a in "$@"; do [ "$a" = --skip-wait ] || [ "$a" = -sw ] && skip=1; done
if [ -e "$WORK/swaync-down" ] && [ $skip = 0 ]; then echo "waited-without-skip-wait $*" >> "$WORK/swaync-calls"; fi
echo "$*" >> "$WORK/swaync-calls"
[ -e "$WORK/swaync-down" ] && exit 1
args=()
for a in "$@"; do [ "$a" = --skip-wait ] || [ "$a" = -sw ] || args+=("$a"); done
touch "$WORK/inhibitors"
case "${args[0]:-}" in
  --inhibitor-add|-Ia) grep -qxF "${args[1]}" "$WORK/inhibitors" || echo "${args[1]}" >> "$WORK/inhibitors" ;;
  --inhibitor-remove|-Ir) grep -vxF "${args[1]}" "$WORK/inhibitors" > "$WORK/inhibitors.tmp"; mv "$WORK/inhibitors.tmp" "$WORK/inhibitors" ;;
  --dnd-on|-dn) echo true > "$WORK/dnd" ;;
  --dnd-off|-df) echo false > "$WORK/dnd" ;;
  --toggle-dnd|-d) if [ "$(cat "$WORK/dnd")" = true ]; then echo false > "$WORK/dnd"; else echo true > "$WORK/dnd"; fi ;;
esac
exit 0
MOCK
REAL_PYTHON=$(command -v python3)
export REAL_PYTHON
cat > "$stubs/python3" <<'MOCK'
#!/bin/bash
if [[ ${1:-} == - ]]; then exec "$REAL_PYTHON" "$@"; fi
echo $$ > "$WORK/overlay-pid"
trap 'echo usr1 >> "$WORK/overlay"; exit 0' USR1
trap 'exit 0' TERM
[ -e "$WORK/self-ends" ] && exit 0
while :; do sleep 0.05; done
MOCK
chmod +x "$stubs"/*

env_loading() {
  env HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
    XDG_RUNTIME_DIR="$work/run" DEMIARCH_LOADING_TIMEOUT="$1" PATH="$stubs:$PATH" bash "$loading" start
}
lock=$work/run/demiarch-loading.$uid.lock
reset() {
  # A loading.sh stopped by a signal leaves its overlay behind, and the overlay still holds the
  # loading lock, so the next start would exit at once. Stop it and wait for the lock.
  [[ -s $work/overlay-pid ]] && kill -KILL "$(cat "$work/overlay-pid")" 2>/dev/null
  for _ in $(seq 100); do flock -n "$lock" true 2>/dev/null && break; sleep 0.05; done
  # The previous screen's watcher may still be writing its last inhibitor removal.
  sleep 0.4
  rm -f "$work"/overlay "$work"/overlay-pid "$work"/swaync-calls "$work"/inhibitors "$work"/not-ready \
    "$work"/self-ends "$work"/swaync-down "$marker" "$home/.config/hypr/loading.disable"
  rm -f "$home/.config/demiarch/startup.json"
  echo "${1:-false}" > "$work/dnd"
}
inhibited() { grep -qxF demiarch-loading "$work/inhibitors" 2>/dev/null; }
# wait_for SECONDS COMMAND...: until COMMAND succeeds or the time is up.
wait_for() {
  local end=$(( $(date +%s%N) + $1 * 1000000000 )); shift
  while ! "$@"; do (( $(date +%s%N) > end )) && return 1; sleep 0.05; done
}
dnd_untouched() { ! grep -qE '(^| )(-d|-dn|-df|-D|--toggle-dnd|--dnd-on|--dnd-off|--get-dnd)( |$)' "$work/swaync-calls" 2>/dev/null; }
start_bg() {  # start_bg TIMEOUT: loading.sh in the background, kept until the desktop is ready
  : > "$work/not-ready"
  rm -f "$marker"
  # setsid: a background job of a non-interactive shell ignores SIGINT, unlike loading.sh
  # started by Hyprland.
  setsid env --default-signal=INT --default-signal=QUIT HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
    XDG_RUNTIME_DIR="$work/run" DEMIARCH_LOADING_TIMEOUT="$1" PATH="$stubs:$PATH" bash "$loading" start &
  job_pid=$!
  background+=("$job_pid")
  # The marker's second line is the loading.sh pid (the background job may be a wrapper).
  for _ in $(seq 100); do [[ -s $marker ]] && break; sleep 0.05; done
  loading_pid=$(sed -n '2p' "$marker" 2>/dev/null)
}

# 1. Normal finish: inhibited while the screen is up, released when the desktop is ready.
reset
start_bg 10
check "normal: pop-ups are inhibited while the loading screen is up" 'wait_for 3 inhibited'
check "normal: the inhibitor is added with --skip-wait, so it never waits for swaync" \
  'grep -q -- "--skip-wait --inhibitor-add demiarch-loading" "$work/swaync-calls"'
rm -f "$work/not-ready"
wait "$job_pid"
check "normal: the inhibitor is removed once the desktop is ready" '! inhibited'
check "normal: the marker is gone afterwards" '[[ ! -e $marker ]]'
check "normal: Do Not Disturb was never changed" 'dnd_untouched && [[ $(cat "$work/dnd") == false ]]'

# 2. The user already had DND on: it stays on.
reset true
start_bg 10
wait_for 3 inhibited
rm -f "$work/not-ready"
wait "$job_pid"
check "DND on before login: still on after the loading screen ends" \
  '! inhibited && dnd_untouched && [[ $(cat "$work/dnd") == true ]]'

# 3. Timeout.
reset
: > "$work/not-ready"
env_loading 1
check "timeout: the inhibitor is removed when the loading screen times out" \
  'grep -q -- "--inhibitor-add demiarch-loading" "$work/swaync-calls" && ! inhibited && [[ ! -e $marker ]]'

# 4. The overlay ends by itself (Esc, a key or a click).
reset
: > "$work/self-ends"
start_bg 10
wait "$job_pid"
check "Esc/click: the inhibitor is removed when the overlay ends by itself" \
  'grep -q -- "--inhibitor-add demiarch-loading" "$work/swaync-calls" && ! inhibited && [[ ! -e $marker ]]'

# 5. Signals to loading.sh.
for sig in TERM INT HUP; do
  reset
  start_bg 10
  wait_for 3 inhibited
  kill -"$sig" "$loading_pid"
  wait "$job_pid"
  check "SIG$sig: the inhibitor is removed when loading.sh is stopped" \
    '[[ -n $loading_pid ]] && ! kill -0 "$loading_pid" 2>/dev/null && wait_for 3 bash -c "! grep -qxF demiarch-loading \"$WORK/inhibitors\" 2>/dev/null" && [[ ! -e $marker ]]'
done

# 6. loading.sh killed outright (no trap can run): the watcher notices and removes it.
reset
start_bg 10
wait_for 3 inhibited
kill -KILL "$loading_pid"
check "SIGKILL: the watcher removes the inhibitor after loading.sh is killed" \
  'wait_for 4 bash -c "! grep -qxF demiarch-loading \"$WORK/inhibitors\" 2>/dev/null"'
check "SIGKILL: the stale marker is cleaned up" 'wait_for 3 bash -c "[[ ! -e $marker ]]"'
kill -KILL "$(cat "$work/overlay-pid" 2>/dev/null)" 2>/dev/null

# 7. swaync starts after loading.sh: nothing is inhibited before it runs, then it is, and the
#    calls never wait for swaync.
reset
: > "$work/swaync-down"
start_bg 10
sleep 0.6
check "late swaync: no inhibitor while swaync is not running yet" '! inhibited'
check "late swaync: swaync-client is never called without --skip-wait" \
  '! grep -q "waited-without-skip-wait" "$work/swaync-calls"'
rm -f "$work/swaync-down"
check "late swaync: the inhibitor is added once swaync comes up, while the screen is still up" \
  'wait_for 3 inhibited && kill -0 "$loading_pid" 2>/dev/null'
# swaync restarted while the screen is up loses its inhibitors; the watcher adds ours again.
: > "$work/inhibitors"
check "restarted swaync: the inhibitor is added again while the screen is up" 'wait_for 3 inhibited'
rm -f "$work/not-ready"
wait "$job_pid"
check "late swaync: the inhibitor is removed when the screen ends" '! inhibited'

# 8. Another app's inhibitor is left alone.
reset
echo other-app > "$work/inhibitors"
start_bg 10
wait_for 3 inhibited
rm -f "$work/not-ready"
wait "$job_pid"
check "other inhibitors: only the loading screen's inhibitor is removed" \
  '! inhibited && grep -qxF other-app "$work/inhibitors"'

# 9. Loading screen turned off: notifications are not touched.
reset
: > "$home/.config/hypr/loading.disable"
env_loading 2
check "loading screen off: swaync is not touched" '[[ ! -s $work/swaync-calls ]]'
reset
DEMIARCH_LOADING=0 env_loading 2
check "DEMIARCH_LOADING=0: swaync is not touched" '[[ ! -s $work/swaync-calls ]]'

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
