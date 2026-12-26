#!/usr/bin/env bash
# shellcheck disable=SC2034  # variables are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Screensaver with rofi open, fullscreen, cursor restore and mouse dismiss (demiArch #280).
# Mock hyprctl, tte, pgrep and pkill in a temporary HOME, plus a fake rofi process that ignores
# SIGTERM. No Hyprland, no display.
#
#   core/tests/test-screensaver-rofi-280.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
ss=$hypr/screensaver.sh
work=$(mktemp -d)
trap 'stop_fake_rofi; rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
ln -s "$hypr/screensaver.txt" "$work/home/.config/hypr/screensaver.txt"
ln -s "$hypr/screensaver-small.txt" "$work/home/.config/hypr/screensaver-small.txt"
export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_STATE_HOME=$work/home/.local/state
export XDG_RUNTIME_DIR=$work/run

# hyprctl: logs every call. Two screens. The active window is the screensaver when
# $MOCK/ss-active exists, otherwise "other". clients -j lists one screensaver window per screen
# when $MOCK/ss-windows exists. layers -j lists a rofi layer with the pid in $MOCK/layer-pid
# while that file exists. cursorpos prints the position in $MOCK/cursor (default 100, 100),
# and logs the time of each read.
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true},{"name":"HDMI-A-1","focused":false}]' ;;
  "activewindow -j")
    if [[ -e $MOCK/ss-active ]]; then printf '{"class":"org.demiarch.screensaver"}'; else printf '{"class":"other"}'; fi ;;
  "clients -j")
    if [[ -e $MOCK/ss-windows ]]; then
      printf '[{"address":"0x5a1","class":"org.demiarch.screensaver","initialClass":"org.demiarch.screensaver"},'
      printf '{"address":"0x5a2","class":"org.demiarch.screensaver","initialClass":"org.demiarch.screensaver"},'
      printf '{"address":"0x111","class":"other","initialClass":"other"}]'
    else printf '[]'; fi ;;
  "layers -j")
    if [[ -e $MOCK/layer-pid ]]; then
      printf '{"DP-1":{"levels":{"3":[{"namespace":"rofi","pid":%s}]}}}' "$(cat "$MOCK/layer-pid")"
    else printf '{"DP-1":{"levels":{}}}'; fi ;;
  cursorpos)
    printf '%s cursorpos\n' "$EPOCHREALTIME" >> "$MOCK/cursorlog"
    cat "$MOCK/cursor" 2>/dev/null || printf '100, 100' ;;
esac
MOCK
cat > "$work/bin/ghostty" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
export PATH=$work/bin:$PATH

if ! command -v gcc >/dev/null || ! command -v script >/dev/null; then
  echo "skip: gcc or script (util-linux) is missing"
  exit 0
fi

# A fake rofi: process name "rofi". With $MOCK/rofi-ignore-term it ignores SIGTERM.
mkdir -p "$work/fake"
cat > "$work/fake-rofi.c" <<'C'
#include <signal.h>
#include <stdlib.h>
#include <unistd.h>
int main(void) {
  if (getenv("ROFI_IGNORE_TERM")) signal(SIGTERM, SIG_IGN);
  for (;;) pause();
  return 0;
}
C
gcc -O0 -o "$work/fake/rofi" "$work/fake-rofi.c"
# tte as a binary named tte, so pgrep -x tte finds it; it stays up 1.5 s.
cat > "$work/fake-tte.c" <<'C'
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(void) {
  const char *dir = getenv("MOCK");
  char path[4096];
  if (dir) { snprintf(path, sizeof path, "%s/tte", dir); FILE *f = fopen(path, "a"); if (f) { fputs("tte\n", f); fclose(f); } }
  usleep(1500 * 1000);
  return 0;
}
C
gcc -O0 -o "$work/bin/tte" "$work/fake-tte.c"

fake_rofi_pid=""
start_fake_rofi() {  # $1: ignore (ignore SIGTERM) or term
  if [[ ${1:-} == ignore ]]; then ROFI_IGNORE_TERM=1 "$work/fake/rofi" & else "$work/fake/rofi" & fi
  fake_rofi_pid=$!; disown "$fake_rofi_pid" 2>/dev/null
  sleep 0.2
}
stop_fake_rofi() { if [[ -n $fake_rofi_pid ]]; then kill -KILL "$fake_rofi_pid" 2>/dev/null; wait "$fake_rofi_pid" 2>/dev/null; fi; fake_rofi_pid=""; }
fake_rofi_alive() { [[ -n $fake_rofi_pid ]] && kill -0 "$fake_rofi_pid" 2>/dev/null && [[ $(cat "/proc/$fake_rofi_pid/comm" 2>/dev/null) == rofi ]]; }

# ─────────────────────────────────────────────── closing rofi before start ──
start_fake_rofi term
: > "$MOCK/hyprctl"
bash "$ss" start >/dev/null 2>&1
sleep 0.1
check "rofi that exits on SIGTERM: start closes it" '! fake_rofi_alive'
check "rofi that exits on SIGTERM: start launches the screensaver windows" '[[ $(grep -c "exec_cmd.*--class=org.demiarch.screensaver" "$MOCK/hyprctl") == 2 ]]'
stop_fake_rofi

start_fake_rofi ignore
bash "$ss" start >/dev/null 2>&1
sleep 0.1
check "rofi that ignores SIGTERM: start escalates to SIGKILL and it is gone (#280)" '! fake_rofi_alive'
stop_fake_rofi

start_fake_rofi ignore
bash "$ss" preview >/dev/null 2>&1
sleep 0.1
check "rofi that ignores SIGTERM: preview escalates to SIGKILL too (#280)" '! fake_rofi_alive'
stop_fake_rofi

# A rofi layer whose process is not named rofi: found through the pid in hyprctl layers.
sleep 60 &
layer_pid=$!
echo "$layer_pid" > "$MOCK/layer-pid"
bash "$ss" start >/dev/null 2>&1
sleep 0.1
check "rofi layer from a process with another name: start closes it by the layer pid (#280)" '! kill -0 $layer_pid 2>/dev/null'
kill -KILL $layer_pid 2>/dev/null
rm -f "$MOCK/layer-pid"

# ─────────────────────────────────────────────── fullscreen and focused ──
touch "$MOCK/ss-windows"
: > "$MOCK/hyprctl"
bash "$ss" start >/dev/null 2>&1
check "start: every screensaver window is set fullscreen (#280)" \
  'grep -qF "window.fullscreen({ window = \"address:0x5a1\", mode = \"fullscreen\", action = \"set\" })" "$MOCK/hyprctl" && grep -qF "window.fullscreen({ window = \"address:0x5a2\", mode = \"fullscreen\", action = \"set\" })" "$MOCK/hyprctl"'
check "start: a screensaver window is focused (#280)" 'grep -qF "hl.dsp.focus({ window = \"address:0x5a1\" })" "$MOCK/hyprctl"'
check "start: other windows are left alone" '! grep -q "0x111" "$MOCK/hyprctl"'
: > "$MOCK/hyprctl"
bash "$ss" preview >/dev/null 2>&1
check "preview: the screensaver windows are set fullscreen and focused too (#280)" \
  'grep -qF "window.fullscreen({ window = \"address:0x5a2\"" "$MOCK/hyprctl" && grep -qF "hl.dsp.focus({ window = \"address:0x5a1\" })" "$MOCK/hyprctl"'

# ─────────────────────────────────────────────── run: mouse and cursor ──
# draw SECONDS: run the screensaver in a terminal for at most SECONDS.
draw() {
  timeout "$1" script -qec "stty cols 120 rows 40; bash '$ss' run" "$work/typescript" >/dev/null 2>&1
}
cursor_restored() { grep -qF 'cursor = { invisible = false }' "$MOCK/hyprctl"; }
cursor_hidden() { grep -qF 'cursor = { invisible = true }' "$MOCK/hyprctl"; }

touch "$MOCK/ss-active"
printf '100, 100' > "$MOCK/cursor"

# Still pointer: keeps running until the timeout.
: > "$MOCK/hyprctl"; : > "$MOCK/tte"
draw 4; rc=$?
check "mouse: a still pointer does not end the screensaver" '[[ $rc == 124 ]]'

# Small jitter after the grace period: ignored.
: > "$MOCK/hyprctl"
( sleep 1.6; printf '104, 103' > "$MOCK/cursor" ) &
draw 4; rc=$?
check "mouse: jitter of a few pixels after the grace period is ignored (#280)" '[[ $rc == 124 ]]'
printf '100, 100' > "$MOCK/cursor"

# Large movement during the startup grace: ignored.
: > "$MOCK/hyprctl"
( sleep 0.3; printf '400, 400' > "$MOCK/cursor" ) &
draw 3; rc=$?
check "mouse: a large movement during the startup grace is ignored (#280)" '[[ $rc == 124 ]]'
printf '100, 100' > "$MOCK/cursor"

# Movement above the threshold after the grace period: ends it and restores the cursor.
: > "$MOCK/hyprctl"
( sleep 1.6; printf '140, 100' > "$MOCK/cursor" ) &
draw 6; rc=$?
check "mouse: movement above the threshold ends the screensaver (#280)" '[[ $rc != 124 ]]'
check "mouse: ending on mouse movement restores the cursor (#280)" 'cursor_hidden && cursor_restored'
printf '100, 100' > "$MOCK/cursor"

# mouse-dismiss off: movement does not end it.
bash "$ss" mouse-dismiss off >/dev/null 2>&1
: > "$MOCK/hyprctl"
( sleep 1.6; printf '300, 300' > "$MOCK/cursor" ) &
draw 4; rc=$?
check "mouse-dismiss off: mouse movement does not end the screensaver (#280)" '[[ $rc == 124 ]]'
bash "$ss" mouse-dismiss on >/dev/null 2>&1
printf '100, 100' > "$MOCK/cursor"

# Focus lost while rofi is open: ends, cursor restored.
rm -f "$MOCK/ss-active"
start_fake_rofi ignore
: > "$MOCK/hyprctl"
draw 6; rc=$?
check "run: another window active with rofi open ends the screensaver (#280)" '[[ $rc != 124 ]]'
check "run: ending because focus was lost restores the cursor (#280)" 'cursor_hidden && cursor_restored'
stop_fake_rofi
touch "$MOCK/ss-active"

# SIGTERM to run (for example the terminal closing): cursor restored.
: > "$MOCK/hyprctl"
timeout 6 script -qec "stty cols 120 rows 40; bash '$ss' run & p=\$!; sleep 1.5; kill -TERM \$p; wait \$p" "$work/typescript" >/dev/null 2>&1
check "run: SIGTERM restores the cursor (#280)" 'cursor_hidden && cursor_restored'

# stop restores the cursor.
: > "$MOCK/hyprctl"
bash "$ss" stop >/dev/null 2>&1
check "stop: restores the cursor" 'cursor_restored'

# Close animation: dismissing sets no_anim on every screensaver window before it is closed,
# so Hyprland skips the close snapshot. The open animation is left alone: the screensaver
# window rule does not set no_anim, and start does not set it either.
rules=$hypr/rules.lua
screensaver_rule() {
  awk '/name = "screensaver"/ { on = 1 } on { print } on && /\}\)/ { exit }' "$rules"
}
touch "$MOCK/ss-windows"
: > "$MOCK/hyprctl"
bash "$ss" stop >/dev/null 2>&1
check "stop: no_anim is set on every screensaver window before it closes" \
  'grep -qF "hl.dsp.window.set_prop({ window = \"address:0x5a1\", prop = \"no_anim\", value = \"1\" })" "$MOCK/hyprctl" && grep -qF "hl.dsp.window.set_prop({ window = \"address:0x5a2\", prop = \"no_anim\", value = \"1\" })" "$MOCK/hyprctl"'
check "stop: no_anim is not set on other windows" '! grep -q "0x111" "$MOCK/hyprctl"'
: > "$MOCK/hyprctl"
bash "$ss" start >/dev/null 2>&1
check "start: the open animation is left alone (no no_anim on start)" '! grep -q "no_anim" "$MOCK/hyprctl"'
check "rules: the screensaver window rule does not disable animations" \
  'screensaver_rule | grep -q "name = \"screensaver\"" && ! screensaver_rule | grep -q "no_anim"'

# Ending from inside the screensaver (mouse movement) goes through the same stop.
touch "$MOCK/ss-active"
printf '100, 100' > "$MOCK/cursor"
: > "$MOCK/hyprctl"
( sleep 1.6; printf '160, 100' > "$MOCK/cursor" ) &
draw 6
check "mouse: ending on mouse movement sets no_anim before the windows close" \
  'grep -qF "prop = \"no_anim\", value = \"1\"" "$MOCK/hyprctl"'
printf '100, 100' > "$MOCK/cursor"


# ─────────────────────── native app-launcher daemon preservation ──
ss_rt=$(mktemp -d)
fake_launcher_dir="$ss_rt/hypr"
mkdir -p "$fake_launcher_dir"
cp "$ss" "$fake_launcher_dir/screensaver.sh"
chmod +x "$fake_launcher_dir/screensaver.sh"
cat > "$fake_launcher_dir/app-launcher.py" <<'PY'
import time
time.sleep(60)
PY
cat > "$fake_launcher_dir/launcher.sh" <<'SH'
#!/usr/bin/env bash
if [[ ${1:-} == dismiss ]]; then
  printf 'dismiss\n' >> "$XDG_RUNTIME_DIR/launcher-dismiss.log"
  rm -f "$XDG_RUNTIME_DIR/demiarch-app-launcher.$(id -u).pid"
fi
SH
chmod +x "$fake_launcher_dir/launcher.sh"

# 1) Open daemon-backed drawer: screensaver start dismisses via launcher.sh and keeps --daemon alive.
python3 "$fake_launcher_dir/app-launcher.py" --daemon &
fake_daemon_pid=$!
printf '%s\n' "$fake_daemon_pid" > "$ss_rt/demiarch-app-launcher.$(id -u).pid"
XDG_RUNTIME_DIR="$ss_rt" bash "$fake_launcher_dir/screensaver.sh" start >/dev/null 2>&1
check "app-launcher daemon: start dismisses an open drawer without killing --daemon"   '[[ -f "$ss_rt/launcher-dismiss.log" && ! -f "$ss_rt/demiarch-app-launcher.$(id -u).pid" ]] && kill -0 "$fake_daemon_pid" 2>/dev/null'

# 2) Idle daemon (no pidfile, even if listed in hyprctl layers): left alive and untouched.
rm -f "$ss_rt/launcher-dismiss.log"
echo "$fake_daemon_pid" > "$MOCK/layer-pid"
XDG_RUNTIME_DIR="$ss_rt" bash "$fake_launcher_dir/screensaver.sh" start >/dev/null 2>&1
check "app-launcher daemon: idle --daemon is left alive and untouched"   '[[ ! -f "$ss_rt/launcher-dismiss.log" ]] && kill -0 "$fake_daemon_pid" 2>/dev/null'
rm -f "$MOCK/layer-pid"
kill -TERM "$fake_daemon_pid" 2>/dev/null; wait "$fake_daemon_pid" 2>/dev/null || true

# 3) One-shot non-daemon app-launcher.py: still terminated on screensaver start.
python3 "$fake_launcher_dir/app-launcher.py" --anchor center &
fake_oneshot_pid=$!
printf '%s\n' "$fake_oneshot_pid" > "$ss_rt/demiarch-app-launcher.$(id -u).pid"
XDG_RUNTIME_DIR="$ss_rt" bash "$fake_launcher_dir/screensaver.sh" start >/dev/null 2>&1
sleep 0.1
check "app-launcher one-shot: non-daemon app-launcher.py is still terminated"   '! kill -0 "$fake_oneshot_pid" 2>/dev/null && [[ ! -f "$ss_rt/demiarch-app-launcher.$(id -u).pid" ]]'
kill -KILL "$fake_oneshot_pid" 2>/dev/null || true
rm -rf "$ss_rt"

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
