#!/usr/bin/env bash
# shellcheck disable=SC2034  # variables are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Screensaver settings (demiArch #157): the command line and saved settings in screensaver.sh,
# the hypridle config it writes, the effects and art the screensaver draws, and the Screensaver
# entry in the dA Settings Hub registry. Mock hyprctl, ghostty, tte, hypridle, pgrep and pkill
# in a temporary HOME. No Hyprland, no display.
#
#   core/tests/test-screensaver-settings.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
ss=$hypr/screensaver.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
ln -s "$hypr/screensaver.txt" "$work/home/.config/hypr/screensaver.txt"
ln -s "$hypr/screensaver-small.txt" "$work/home/.config/hypr/screensaver-small.txt"
config=$work/home/.config/demiarch/screensaver.conf
idle_conf=$work/home/.local/state/demiarch/hypridle.conf

cat > "$work/bin/tte" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK/tte"
sleep 0.3
MOCK
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true}]' ;;
  "activewindow -j") printf '{"class":"other"}' ;;
esac
MOCK
cat > "$work/bin/ghostty" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
cat > "$work/bin/hypridle" <<'MOCK'
#!/usr/bin/env bash
printf 'hypridle %s\n' "$*" >> "$MOCK/hypridle"
MOCK
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_STATE_HOME=$work/home/.local/state
export XDG_RUNTIME_DIR=$work/run PATH=$work/bin:$PATH
: > "$MOCK/tte"; : > "$MOCK/hyprctl"; : > "$MOCK/hypridle"

run() { bash "$ss" "$@" > "$work/out" 2> "$work/err"; }
out() { cat "$work/out"; }
defaults=$'enabled: on\ntimeout: 5m (300 seconds)\neffects: random\nart: logo\nscreen-off: off\nlock: off
mouse-dismiss: on
mode: logo'

# ─────────────────────────────────────────────────────────────────────────── defaults ──
check "defaults: status prints on, 5 minutes, random effects, the logo, no screen off, no lock, mouse dismiss on" \
  'run status && [[ $(out) == "$defaults" ]]'
check "defaults: nothing is written until a setting changes" '[[ ! -e $config ]]'
run write-idle-config
check "defaults: the generated hypridle config has the one screensaver listener at 300 seconds, like the shipped one" \
  '[[ $(grep -c "^listener" "$idle_conf") == 1 ]] && grep -qx "    timeout = 300" "$idle_conf" && grep -qx "    on-timeout = pidof hyprlock || ~/.config/hypr/screensaver.sh start" "$idle_conf" && ! grep -q "disable" "$idle_conf"'
check "defaults: the generated general section matches the shipped hypridle.conf" \
  'diff <(sed -n "/^general/,/^}/p" "$idle_conf") <(sed -n "/^general/,/^}/p" "$hypr/hypridle.conf") >/dev/null'
check "login: autostart starts hypridle through screensaver.sh idle" \
  'grep -q "screensaver.sh idle" "$hypr/autostart.lua" && ! grep -q "exec_cmd(\"hypridle\")" "$hypr/autostart.lua"'
: > "$MOCK/hypridle"
run idle
check "login: screensaver.sh idle starts hypridle with the generated config" \
  'grep -qx "hypridle -c $idle_conf" "$MOCK/hypridle"'

# ─────────────────────────────────────────────────────────────────────── on and off ──
run disable
check "off: disable saves enabled=off and status shows it" 'grep -qx "enabled=off" "$config" && run status && grep -qx "enabled: off" "$work/out"'
run write-idle-config
check "off: the generated hypridle config has no listener" '! grep -q "^listener" "$idle_conf"'
: > "$MOCK/hyprctl"
run start
check "off: start (from hypridle) opens nothing" '! grep -q "exec_cmd" "$MOCK/hyprctl"'
: > "$MOCK/hyprctl"
run preview
check "off: preview still opens the screensaver" 'grep -q "exec_cmd.*--class=org.demiarch.screensaver" "$MOCK/hyprctl"'
check "preview: Ghostty centers the terminal grid with equal leftover padding (#165)" \
  'grep -q -- "--window-padding-balance=equal" "$MOCK/hyprctl"'
check "preview: Ghostty keeps the same explicit padding on all four sides of the grid (#195)" \
  'px=$(grep -o -- "--window-padding-x=[0-9]*" "$MOCK/hyprctl" | head -n1 | cut -d= -f2); py=$(grep -o -- "--window-padding-y=[0-9]*" "$MOCK/hyprctl" | head -n1 | cut -d= -f2); [[ -n $px && $px == "$py" ]] && (( px > 0 )) && ! grep -qE -- "--window-padding-[xy]=0( |$)" "$MOCK/hyprctl"'
check "preview: the screensaver padding uses the black background color (#195)" \
  'grep -q -- "--window-padding-color=background" "$MOCK/hyprctl" && grep -q -- "--background=#000000" "$MOCK/hyprctl"'
check "preview: the screensaver padding is 16 points, about one row less on each side (#295)" \
  'grep -q -- "--window-padding-x=16 " "$MOCK/hyprctl" && grep -q -- "--window-padding-y=16 " "$MOCK/hyprctl"'
run enable
check "on: enable saves enabled=on" 'grep -qx "enabled=on" "$config"'
bash "$ss" frobnicate >/dev/null 2>&1; rc=$?
check "unknown command: fails with exit 1" '[[ $rc == 1 ]]'

# ───────────────────────────────────────────────────────────────────────── idle time ──
run timeout 10
check "timeout: 10 means 10 minutes" '[[ $(bash "$ss" get timeout) == 600 ]]'
run timeout 90s
check "timeout: 90s is 90 seconds, shown as 1m 30s" '[[ $(bash "$ss" get timeout) == 90 ]] && run status && grep -qx "timeout: 1m 30s (90 seconds)" "$work/out"'
run timeout 1h
check "timeout: 1h is 3600 seconds" '[[ $(bash "$ss" get timeout) == 3600 ]]'
check "timeout: the generated hypridle config uses the new time" 'grep -qx "    timeout = 3600" "$idle_conf"'
run timeout 2m; saved=$(cat "$config")
bash "$ss" timeout 5s >/dev/null 2>&1; rc1=$?
bash "$ss" timeout soon >/dev/null 2>&1; rc2=$?
bash "$ss" timeout 25h >/dev/null 2>&1; rc3=$?
check "timeout: under 10 seconds, words and over 24 hours are refused and change nothing" \
  '[[ $rc1 == 1 && $rc2 == 1 && $rc3 == 1 && $(cat "$config") == "$saved" ]]'

# ─────────────────────────────────────────────────────────────────────────── effects ──
check "effects --list: lists the tte effects, including matrix and rain" \
  'run effects --list && grep -qx matrix "$work/out" && grep -qx rain "$work/out" && (( $(wc -l < "$work/out") >= 30 ))'
run effects Matrix rain,beams
check "effects: a list is saved, lower-cased, commas allowed" '[[ $(bash "$ss" get effects) == "matrix rain beams" ]]'
bash "$ss" effects matrix nope >/dev/null 2>&1; rc=$?
check "effects: an unknown effect is refused and changes nothing" '[[ $rc == 1 && $(bash "$ss" get effects) == "matrix rain beams" ]]'
run effects random
check "effects: random goes back to the random mix" '[[ $(bash "$ss" get effects) == random ]]'

# What run draws: the loop, ended by the mocked focus change (active window is not the screensaver).
draw() {
  : > "$MOCK/tte"
  timeout 8 script -qec "stty cols 120 rows 40; bash '$ss' run" "$work/typescript" >/dev/null 2>&1
}
if command -v script >/dev/null; then
  run effects beams
  draw
  check "run: with one effect chosen, that effect is drawn" '[[ -s $MOCK/tte ]] && ! grep -qv " beams --final-gradient-stops" "$MOCK/tte"'
  run effects random
  printf ' /\\_/\\\n( o.o )\n > ^ <\n' > "$work/cat.txt"
  run art "$work/cat.txt"
  check "art: a custom file is copied to the state folder and saved" \
    '[[ $(bash "$ss" get art) == "$XDG_STATE_HOME/demiarch/screensaver-art.txt" ]] && cmp -s "$work/cat.txt" "$XDG_STATE_HOME/demiarch/screensaver-art.txt"'
  rm -f "$work/cat.txt"
  draw
  check "art: the screensaver draws the custom copy, even after the original is gone" \
    'grep -q -- "-i $XDG_STATE_HOME/demiarch/screensaver-art.txt " "$MOCK/tte"'
  run art logo
  check "art: logo switches back to the demiArch logo" '[[ $(bash "$ss" get art) == logo ]]'
  draw
  check "art: the screensaver draws screensaver.txt again" 'grep -q -- "-i $XDG_CONFIG_HOME/hypr/screensaver.txt " "$MOCK/tte"'
  check "run: the canvas still uses the full terminal height" \
    '[[ -s $MOCK/tte ]] && ! grep -qv -- "--canvas-height 40" "$MOCK/tte"'
  check "run: the screen and scrollback are cleared before each animation" \
    'clear=$(printf "\033[H\033[2J\033[3J"); (( $(grep -c . "$MOCK/tte") >= 2 )) && (( $(grep -aFo "$clear" "$work/typescript" | wc -l) >= 2 ))'
else
  echo "skip run/art drawing checks: script (util-linux) is missing"
fi
: > "$work/empty.txt"
bash "$ss" art "$work/empty.txt" >/dev/null 2>&1; rc1=$?
bash "$ss" art "$work/no-such.txt" >/dev/null 2>&1; rc2=$?
check "art: an empty file or a missing file is refused" '[[ $rc1 == 1 && $rc2 == 1 && $(bash "$ss" get art) == logo ]]'

# ──────────────────────────────────────────────────────────────────── screen off, lock ──
run timeout 5
run screen-off 10m
run write-idle-config
check "screen-off: a second listener turns the screen off 10 minutes after the screensaver starts, and back on at resume" \
  '[[ $(grep -c "^listener" "$idle_conf") == 2 ]] && grep -qx "    timeout = 900" "$idle_conf" && grep -q "disable" "$idle_conf" && grep -q "^    on-resume = .*enable" "$idle_conf"'
run screen-off off
check "screen-off: off removes the second listener" 'run write-idle-config && [[ $(grep -c "^listener" "$idle_conf") == 1 ]]'
run lock on
run write-idle-config
check "lock: on locks through loginctl lock-session when the screensaver starts" \
  'grep -qx "    on-timeout = pidof hyprlock || ~/.config/hypr/screensaver.sh start; loginctl lock-session" "$idle_conf"'
run lock off
check "lock: off again, no lock on idle" 'run write-idle-config && ! grep -q "^    on-timeout = .*lock-session" "$idle_conf"'
bash "$ss" lock maybe >/dev/null 2>&1; rc=$?
check "lock: a value other than on or off is refused" '[[ $rc == 1 ]]'

# ──────────────────────────────────────────────────────────────── bad saved values, reset ──
printf 'timeout=abc\neffects=nosuch\nlock=maybe\nart=/no/such/art.txt\n' > "$config"
check "saved file: invalid values fall back to the defaults" \
  '[[ $(bash "$ss" get timeout) == 300 && $(bash "$ss" get effects) == random && $(bash "$ss" get lock) == off && $(bash "$ss" get art) == logo ]]'
run timeout 3
run lock on
run reset
check "reset: back to the defaults" 'run status && [[ $(out) == "$defaults" ]]'

# ─────────────────────────────────────────────────────────────── restart of hypridle ──
mkdir -p "$work/bin2"
cat > "$work/bin2/hypridle" <<'MOCK'
#!/usr/bin/env bash
printf 'hypridle %s\n' "$*" >> "$MOCK/hypridle"
exec sleep 30
MOCK
cat > "$work/bin2/pgrep" <<'MOCK'
#!/usr/bin/env bash
if [[ " $* " == *" -x hypridle "* ]]; then /usr/bin/pgrep -u "$(id -u)" -f "^sleep 30$" >/dev/null && exit 0; exit 1; fi
exec /usr/bin/pgrep "$@"
MOCK
cat > "$work/bin2/pkill" <<'MOCK'
#!/usr/bin/env bash
if [[ " $* " == *" -x hypridle "* ]]; then /usr/bin/pkill -u "$(id -u)" -f "^sleep 30$"; exit 0; fi
exec /usr/bin/pkill "$@"
MOCK
chmod +x "$work/bin2/"*
sleep 30 & fake=$!
sleep 0.2
: > "$MOCK/hypridle"
PATH=$work/bin2:$PATH bash "$ss" timeout 7 >/dev/null 2>&1
sleep 0.3
check "apply: changing an idle setting restarts a running hypridle on the generated config" \
  'grep -qx "hypridle -c $idle_conf" "$MOCK/hypridle" && ! kill -0 $fake 2>/dev/null'
pkill -u "$(id -u)" -f "^sleep 30$" 2>/dev/null

# ─────────────────────────────────────────────────────────────────────── settings app ──
bash "$ss" reset
check "settings app: screensaver-settings.py --dump prints the settings as JSON" \
  'python3 "$hypr/screensaver-settings.py" --dump | jq -e ".enabled == \"on\" and .timeout == \"300\" and .lock == \"off\" and (.\"effect-names\" | index(\"matrix\"))" >/dev/null'
check "settings app: Screensaver is registered in the dA Settings Hub and starts screensaver.sh settings" \
  'f=$repo/desktops/shared/settings-apps/demiarch-screensaver.desktop; desktop-file-validate "$f" && grep -qx "X-demiArch-Action=screensaver.sh settings" "$f" && bash "$hypr/settings.sh" list | cut -f1 | grep -qx screensaver'
check "settings app: screensaver-settings.py is linked into ~/.config/hypr by the screensaver module" \
  '[[ $(grep "^links=" "$repo/packages/screensaver.conf") == *"screensaver-settings.py:~/.config/hypr/screensaver-settings.py"* ]]'
check "scripts: screensaver.sh and this test are ShellCheck-clean at warning level" \
  'shellcheck -S warning "$ss" "$repo/tests/test-screensaver-settings.sh"'
check "settings app: screensaver-settings.py compiles" 'python3 -m py_compile "$hypr/screensaver-settings.py"'

# ─────────────────────────────────────────────────────────── rofi open (#239) ──
# An open rofi menu keeps keyboard focus, so the screensaver never becomes the active window
# and used to close itself after a moment; hypridle then started it again on the next idle.
# start and preview close this account's rofi first, and run does not treat an open rofi as
# the user moving focus away. Mock pgrep/pkill track a fake rofi through $MOCK/rofi-open.
mkdir -p "$work/bin3"
cat > "$work/bin3/pgrep" <<'MOCK'
#!/usr/bin/env bash
if [[ " $* " == *" -x rofi "* ]]; then [[ -e $MOCK/rofi-open ]] && exit 0; exit 1; fi
if [[ " $* " == *"--class=org.demiarch.screensaver"* ]]; then [[ -e $MOCK/screensaver-up ]] && exit 0; exit 1; fi
exec /usr/bin/pgrep "$@"
MOCK
cat > "$work/bin3/pkill" <<'MOCK'
#!/usr/bin/env bash
printf 'pkill %s\n' "$*" >> "$MOCK/pkill"
if [[ " $* " == *" -x rofi "* ]]; then rm -f "$MOCK/rofi-open"; exit 0; fi
exit 0
MOCK
chmod +x "$work/bin3/"*
path3=$work/bin3:$PATH
: > "$MOCK/pkill"

# start with rofi open: rofi is closed before the screensaver windows are launched.
touch "$MOCK/rofi-open"; : > "$MOCK/hyprctl"; : > "$MOCK/pkill"
PATH=$path3 bash "$ss" start >/dev/null 2>&1
check "rofi open: start closes this account's rofi (#239)" '! [[ -e $MOCK/rofi-open ]] && grep -q -- "-x rofi" "$MOCK/pkill"'
check "rofi open: start still launches the screensaver" 'grep -q "exec_cmd.*--class=org.demiarch.screensaver" "$MOCK/hyprctl"'

# preview with rofi open does the same.
touch "$MOCK/rofi-open"; : > "$MOCK/pkill"
PATH=$path3 bash "$ss" preview >/dev/null 2>&1
check "rofi open: preview closes rofi too (#239)" '! [[ -e $MOCK/rofi-open ]] && grep -q -- "-x rofi" "$MOCK/pkill"'

# no rofi open: nothing is killed.
rm -f "$MOCK/rofi-open"; : > "$MOCK/pkill"
PATH=$path3 bash "$ss" start >/dev/null 2>&1
check "no rofi: start does not call pkill for rofi" '! grep -q -- "-x rofi" "$MOCK/pkill"'

# turned off: start from hypridle opens nothing and leaves an open rofi alone.
bash "$ss" disable >/dev/null 2>&1
touch "$MOCK/rofi-open"; : > "$MOCK/pkill"; : > "$MOCK/hyprctl"
PATH=$path3 bash "$ss" start >/dev/null 2>&1
check "off: start leaves an open rofi alone and opens nothing" '[[ -e $MOCK/rofi-open ]] && ! grep -q -- "-x rofi" "$MOCK/pkill" && ! grep -q "exec_cmd" "$MOCK/hyprctl"'
bash "$ss" enable >/dev/null 2>&1

# already running: start does nothing and leaves rofi alone.
touch "$MOCK/screensaver-up" "$MOCK/rofi-open"; : > "$MOCK/pkill"; : > "$MOCK/hyprctl"
PATH=$path3 bash "$ss" start >/dev/null 2>&1
check "already running: start leaves rofi alone and opens no second screensaver" '[[ -e $MOCK/rofi-open ]] && ! grep -q -- "-x rofi" "$MOCK/pkill" && ! grep -q "exec_cmd" "$MOCK/hyprctl"'
rm -f "$MOCK/screensaver-up" "$MOCK/rofi-open"

# run: the mocked active window is "other". Without rofi the screensaver ends (as before).
# With rofi open it ends too: an open rofi no longer keeps the screensaver running in the
# background with the cursor hidden (#280).
# The mock tte above is a bash script, so pgrep -x tte never sees it and run never reaches its
# focus check. For these checks tte is a small binary named tte that logs and stays up 1.5 s.
if command -v script >/dev/null && command -v gcc >/dev/null; then
  cat > "$work/fake-tte.c" <<'C'
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(int argc, char **argv) {
  const char *dir = getenv("MOCK");
  char path[4096];
  if (dir) {
    snprintf(path, sizeof path, "%s/tte", dir);
    FILE *f = fopen(path, "a");
    if (f) { for (int i = 1; i < argc; i++) fprintf(f, "%s%s", argv[i], i + 1 < argc ? " " : ""); fputc('\n', f); fclose(f); }
  }
  usleep(1500 * 1000);
  return 0;
}
C
  gcc -O0 -o "$work/bin3/tte" "$work/fake-tte.c"
  draw3() {  # $1: seconds before timeout kills it
    : > "$MOCK/tte"
    timeout "$1" script -qec "stty cols 120 rows 40; PATH=\"$path3\" bash '$ss' run" "$work/typescript3" >/dev/null 2>&1
  }
  rm -f "$MOCK/rofi-open"
  draw3 8; rc_none=$?
  n_none=$(grep -c . "$MOCK/tte")
  check "run: without rofi, focus on another window still ends the screensaver" '[[ $rc_none != 124 ]] && (( n_none >= 1 ))'
  touch "$MOCK/rofi-open"
  draw3 6; rc_rofi=$?
  n_rofi=$(grep -c . "$MOCK/tte")
  check "run: with rofi open and another window active, the screensaver ends (#280)" '[[ $rc_rofi != 124 ]] && (( n_rofi >= 1 ))'
  rm -f "$MOCK/rofi-open"
else
  echo "skip run focus checks for rofi: script (util-linux) or gcc is missing"
fi

# mouse-dismiss setting (#280)
bash "$ss" reset >/dev/null 2>&1
check "mouse-dismiss: on by default" '[[ $(bash "$ss" get mouse-dismiss) == on ]] && grep -qx "mouse-dismiss: on" <<< "$(bash "$ss" status)"'
bash "$ss" mouse-dismiss off >/dev/null 2>&1
check "mouse-dismiss: off is saved in screensaver.conf and shown by get and status" \
  'grep -qx "mouse-dismiss=off" "$config" && [[ $(bash "$ss" get mouse-dismiss) == off ]] && grep -qx "mouse-dismiss: off" <<< "$(bash "$ss" status)"'
bash "$ss" lock on >/dev/null 2>&1
check "mouse-dismiss: saving another setting keeps mouse-dismiss=off" 'grep -qx "mouse-dismiss=off" "$config" && grep -qx "lock=on" "$config"'
bash "$ss" mouse-dismiss maybe >/dev/null 2>&1; rc=$?
check "mouse-dismiss: a value other than on or off is refused" '[[ $rc == 1 ]] && grep -qx "mouse-dismiss=off" "$config"'
bash "$ss" mouse-dismiss on >/dev/null 2>&1
check "mouse-dismiss: on again" '[[ $(bash "$ss" get mouse-dismiss) == on ]]'
bash "$ss" mouse-dismiss off >/dev/null 2>&1
bash "$ss" reset >/dev/null 2>&1
check "mouse-dismiss: reset goes back to on" '[[ $(bash "$ss" get mouse-dismiss) == on ]]'
printf 'mouse-dismiss=maybe\n' >> "$config"
check "mouse-dismiss: an invalid saved value falls back to on" '[[ $(bash "$ss" get mouse-dismiss) == on ]]'
bash "$ss" reset >/dev/null 2>&1
check "settings app: --dump includes mouse-dismiss" \
  'python3 "$hypr/screensaver-settings.py" --dump | jq -e ".\"mouse-dismiss\" == \"on\"" >/dev/null'
check "settings app: the window has the End on mouse movement switch, which runs screensaver.sh mouse-dismiss" \
  'grep -q "End on mouse movement" "$hypr/screensaver-settings.py" && grep -qF "[\"mouse-dismiss\", \"on\" if state else \"off\"]" "$hypr/screensaver-settings.py"'


# show_on_top retries until the screensaver window appears. sleep changes $_, so the loop
# counter must be a separate local variable.
retry=$work/retry
mkdir -p "$retry/bin"
cat > "$retry/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
if [[ "$*" == "clients -j" ]]; then
  sleeps=0
  [[ ! -f $RETRY/sleeps ]] || sleeps=$(wc -l < "$RETRY/sleeps")
  if (( sleeps >= 2 )); then
    printf '[{"class":"org.demiarch.screensaver","address":"0xabc"}]'
  else
    printf '[]'
  fi
else
  printf '%s\n' "$*" >> "$RETRY/dispatch"
fi
MOCK
cat > "$retry/bin/sleep" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$RETRY/sleeps"
exec /bin/sleep "$@"
MOCK
chmod +x "$retry/bin/hyprctl" "$retry/bin/sleep"
RETRY=$retry PATH="$retry/bin:$PATH" timeout 10 bash -c '
  source <(sed -n "/^screensaver_windows()/,/^}/p; /^show_on_top()/,/^}/p" "$1")
  class=org.demiarch.screensaver
  show_on_top 40
' _ "$ss" > "$retry/out" 2> "$retry/err"
retry_ok() {
  local ok=0
  [[ $(wc -l < "$retry/sleeps") -eq 2 ]] || ok=1
  grep -qF 'hl.dsp.window.float({ window = "address:0xabc", action = "set" })' "$retry/dispatch" || ok=1
  grep -qF 'hl.dsp.window.fullscreen' "$retry/dispatch" || ok=1
  grep -qF 'hl.dsp.focus' "$retry/dispatch" || ok=1
  [[ ! -s $retry/err ]] || ok=1
  if (( ok )); then cat "$retry/err" >&2; fi
  return "$ok"
}
check "show_on_top: a window found on the third try is floated without arithmetic errors" retry_ok

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
