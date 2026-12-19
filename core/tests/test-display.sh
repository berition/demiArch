#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# Display settings (demiArch #27): runs shared/hypr/display.sh against a mock hyprctl and a mock
# rofi. No Hyprland, no rofi window.
#
#   core/tests/test-display.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
display=$repo/desktops/shared/hypr/display.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok() { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
# Mock hyprctl: monitors in $MOCK/monitors.json; eval and reload calls logged to $MOCK/log.
# $MOCK/refuse, when present, makes eval refuse.
set -u
if [[ ${1:-} == monitors && ${2:-} == -j ]]; then cat "$MOCK/monitors.json"; exit 0; fi
if [[ ${1:-} == eval ]]; then
  echo "eval $2" >> "$MOCK/log"
  if [[ -e $MOCK/refuse ]]; then echo "error: invalid mode"; exit 0; fi
  # Apply the mode and scale to the mock monitor, so later reads see the change.
  python3 - "$MOCK/monitors.json" "$2" <<'PY'
import json, re, sys
path, code = sys.argv[1], sys.argv[2]
mons = json.load(open(path))
m = re.search(r'output = "([^"]+)", mode = "([^"]+)"', code)
s = re.search(r'scale = ("auto"|[0-9.]+)', code)
for mon in mons:
    if m and mon["name"] == m.group(1):
        mode = m.group(2)
        wh, _, rate = mode.partition("@")
        if "x" in wh:
            mon["width"], mon["height"] = map(int, wh.split("x"))
        if rate:
            mon["refreshRate"] = float(rate)
        if s and s.group(1) != '"auto"':
            mon["scale"] = float(s.group(1))
json.dump(mons, open(path, "w"))
PY
  echo ok; exit 0
fi
if [[ ${1:-} == reload ]]; then
  echo reload >> "$MOCK/log"
  cp "$MOCK/monitors.initial.json" "$MOCK/monitors.json"
  exit 0
fi
exit 0
MOCK
cat > "$work/bin/rofi" <<'MOCK'
#!/usr/bin/env bash
# Mock rofi: logs its arguments, answers with the next line of $MOCK/answers (or fails, as
# Escape does, when there is none). The line "SLEEP" waits, to test the timeout.
set -u
cat > /dev/null
printf '%s\n' "$*" >> "$MOCK/rofi-args"
answer=""
if [[ -s $MOCK/answers ]]; then
  answer=$(head -n 1 "$MOCK/answers")
  tail -n +2 "$MOCK/answers" > "$MOCK/answers.next" && mv "$MOCK/answers.next" "$MOCK/answers"
fi
[[ $answer == SLEEP ]] && sleep 30
[[ -n $answer ]] || exit 1
printf '%s\n' "$answer"
MOCK
chmod +x "$work/bin/hyprctl" "$work/bin/rofi"
# Mock xrdb: display.sh syncs Xft.dpi through xdpi.sh (#110); the calls are logged, and the real
# X server is never touched.
cat > "$work/bin/xrdb" <<'MOCK'
#!/usr/bin/env bash
echo "xrdb $* < $(cat | tr '\n' ' ')" >> "$MOCK/xrdb-log"
MOCK
chmod +x "$work/bin/xrdb"

cat > "$work/mock/monitors.initial.json" <<'JSON'
[
  {"name": "DP-1", "width": 3840, "height": 2160, "refreshRate": 60.0, "x": 0, "y": 0,
   "scale": 1.0, "transform": 0,
   "availableModes": ["3840x2160@120.00Hz", "3840x2160@60.00Hz", "2560x1440@120.00Hz",
                      "2560x1440@59.95Hz", "1920x1080@60.00Hz", "1920x1080@59.94Hz",
                      "1920x1080i@60.00Hz"]},
  {"name": "eDP-1", "width": 1920, "height": 1080, "refreshRate": 60.0, "x": 3840, "y": 0,
   "scale": 1.25, "transform": 0, "availableModes": ["1920x1080@60.00Hz"]}
]
JSON

export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_RUNTIME_DIR=$work/run
export PATH=$work/bin:$PATH HYPRLAND_INSTANCE_SIGNATURE=mock DEMIARCH_DISPLAY_CONFIRM_SECONDS=2
saved=$HOME/.config/hypr/display.lua

reset_state() {
  cp "$MOCK/monitors.initial.json" "$MOCK/monitors.json"
  rm -f "$saved" "$MOCK/refuse"; : > "$MOCK/log"; : > "$MOCK/answers"; : > "$MOCK/rofi-args"; : > "$MOCK/xrdb-log"
}
answers() { printf '%s\n' "$@" > "$MOCK/answers"; }

reset_state
check "list shows both monitors with mode and scale" \
  '[[ $(bash "$display" list) == $'"'"'DP-1 3840x2160@60.00 1\neDP-1 1920x1080@60.00 1.25'"'"' ]]'
check "resolutions are unique, largest first, interlaced left out" \
  '[[ $(bash "$display" resolutions DP-1) == $'"'"'3840x2160\n2560x1440\n1920x1080'"'"' ]]'
check "refresh rates are those of the chosen resolution, fastest first" \
  '[[ $(bash "$display" rates DP-1 2560x1440) == $'"'"'120.00\n59.95'"'"' ]]'
check "refresh rates of 1920x1080" \
  '[[ $(bash "$display" rates DP-1 1920x1080) == $'"'"'60.00\n59.94'"'"' ]]'

reset_state; answers Keep
bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
check "apply sends hl.monitor through hyprctl eval, keeping position and rotation" \
  'grep -qxF "eval hl.monitor({ output = \"DP-1\", mode = \"3840x2160@120.00\", position = \"0x0\", scale = 1.5, transform = 0 })" "$MOCK/log"'
check "kept change is saved to ~/.config/hypr/display.lua" \
  'grep -q "^-- display: DP-1$" "$saved" && grep -q "mode = \"3840x2160@120.00\"" "$saved" && grep -q "scale = 1.5" "$saved"'
check "display.lua is valid Lua" 'luac -p "$saved"'
check "the confirm question counts down" 'grep -q "Reverts in 2s" "$MOCK/rofi-args"'

answers Keep
bash "$display" apply eDP-1 1920x1080@60.00 auto >/dev/null 2>&1
check "a second monitor gets its own block, scale auto quoted" \
  'grep -q "^-- display: eDP-1$" "$saved" && grep -q "output = \"eDP-1\".*position = \"3840x0\", scale = \"auto\"" "$saved" && [[ $(grep -c "^-- display: " "$saved") == 2 ]]'
answers Keep
bash "$display" apply DP-1 2560x1440@59.95 1.25 >/dev/null 2>&1
check "changing a monitor replaces its block instead of adding one" \
  '[[ $(grep -c "^-- display: DP-1$" "$saved") == 1 ]] && grep -q "DP-1\", mode = \"2560x1440@59.95\"" "$saved" && grep -q "^-- display: eDP-1$" "$saved"'
check "display.lua still valid Lua after edits" 'luac -p "$saved"'

reset_state; answers Revert
bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1
check "Revert puts the previous mode and scale back live" \
  '[[ $(tail -n 1 "$MOCK/log") == "eval hl.monitor({ output = \"DP-1\", mode = \"3840x2160@60.00\", position = \"0x0\", scale = 1, transform = 0 })" ]]'
check "Revert saves nothing" '[[ ! -e $saved ]]'

reset_state; answers SLEEP
bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1
check "no answer before the timeout reverts and saves nothing" \
  '[[ $(tail -n 1 "$MOCK/log") == *"mode = \"3840x2160@60.00\""* && ! -e $saved ]]'

reset_state; touch "$MOCK/refuse"; answers Keep
bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1; rc=$?
check "a refused mode fails, asks nothing and saves nothing" \
  '[[ $rc != 0 && ! -s $MOCK/rofi-args && ! -e $saved ]]'

reset_state
bash "$display" apply DP-1 1920x1080@60.00 9 >/dev/null 2>&1
bash "$display" apply DP-1 1920x1080@60.00 abc >/dev/null 2>&1
bash "$display" apply DP-1 'bad;mode' 1 >/dev/null 2>&1
bash "$display" apply 'DP 1' 1920x1080 1 >/dev/null 2>&1
bash "$display" apply HDMI-A-9 1920x1080 1 >/dev/null 2>&1
check "bad scales, modes, names and unknown monitors never reach Hyprland" '[[ ! -s $MOCK/log && ! -e $saved ]]'

reset_state; answers Keep Keep Keep
bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
bash "$display" apply eDP-1 1920x1080@60.00 1.25 >/dev/null 2>&1
bash "$display" reset DP-1 >/dev/null 2>&1
check "reset of one monitor drops only its block and reloads" \
  '! grep -q "^-- display: DP-1$" "$saved" && [[ $(grep -c "^-- display: eDP-1$" "$saved") == 1 ]] && grep -qx reload "$MOCK/log"'
answers Keep
bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
before=$(cat "$saved")
answers Revert
bash "$display" reset >/dev/null 2>&1
check "reverted reset restores the saved file" '[[ $(cat "$saved") == "$before" ]]'
answers Keep
bash "$display" reset >/dev/null 2>&1
check "kept reset of every monitor removes display.lua" '[[ ! -e $saved ]]'

# The interactive menu: pick the monitor, change the refresh rate, keep it.
reset_state
answers "DP-1  3840x2160 @ 60.00  scale 1" "Refresh rate    60.00 Hz" "120.00 Hz" Keep Back
bash "$display" >/dev/null 2>&1
check "menu: monitor, refresh rate, keep saves 3840x2160@120.00" \
  'grep -q "mode = \"3840x2160@120.00\", position = \"0x0\", scale = 1," "$saved"'

# Menu: resolution change keeps the refresh rate when the new resolution has it.
reset_state
jq '.[0:1]' "$MOCK/monitors.initial.json" > "$MOCK/monitors.json"
answers "Resolution      3840 × 2160" "1920 × 1080" Keep Back
bash "$display" >/dev/null 2>&1
check "menu with one monitor skips the picker; 1920x1080 keeps 60.00 Hz" \
  'grep -q "mode = \"1920x1080@60.00\"" "$saved" && ! grep -q -- "-p Monitor" "$MOCK/rofi-args"'


# ── Review fixes (PR #30): stopping display.sh during the countdown, lock scope, disabled monitors ──
both_monitors=$'DP-1 3840x2160@60.00 1\neDP-1 1920x1080@60.00 1.25'
temp_files() { find "$XDG_RUNTIME_DIR" -maxdepth 1 -name 'demiarch-display.*' ! -name '*.lock' | wc -l; }
# countdown_pids: the mock rofi waiting on the countdown (and its sleep), if any.
countdown_pids() { pgrep -f "^sleep 30$" ; }

# wait_for_countdown: wait until the countdown question is on screen.
wait_for_countdown() {
  local i
  for (( i = 0; i < 100; i++ )); do
    grep -q "Reverts in" "$MOCK/rofi-args" 2>/dev/null && [[ -n $(countdown_pids) ]] && return 0
    sleep 0.05
  done
  return 1
}

for sig in TERM INT HUP; do
  reset_state; answers SLEEP
  set -m
  DEMIARCH_DISPLAY_CONFIRM_SECONDS=30 bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1 &
  pid=$!
  wait_for_countdown || bad "SIG$sig: countdown question never appeared (change)"
  applied=$(jq -r '.[0] | "\(.width)x\(.height) \(.scale)"' "$MOCK/monitors.json")
  start=$SECONDS
  kill -"$sig" "$pid"; wait "$pid"; rc=$?
  set +m
  sleep 0.3
  check "SIG$sig during the countdown of a change exits promptly (status $rc, $(( SECONDS - start ))s), applied was $applied" \
    '[[ $rc == 143 || $rc == 130 || $rc == 129 ]] && (( SECONDS - start < 5 ))'
  check "SIG$sig during the countdown of a change closes the countdown question" '[[ -z $(countdown_pids) ]]'
  check "SIG$sig during the countdown of a change puts the previous mode and scale back" \
    '[[ $(jq -r ".[0] | \"\(.width)x\(.height)@\(.refreshRate) \(.scale)\""  "$MOCK/monitors.json") == "3840x2160@60.0 1.0" ]] && [[ $(tail -n 1 "$MOCK/log") == *"mode = \"3840x2160@60.00\""*"scale = 1,"* ]] && [[ ! -e $saved ]]' 
  check "SIG$sig during the countdown of a change leaks no temp file" '[[ $(temp_files) == 0 ]]'
done

for sig in TERM INT HUP; do
  reset_state; answers Keep Keep Keep
  bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
  bash "$display" apply eDP-1 1920x1080@60.00 1.25 >/dev/null 2>&1
  before=$(cat "$saved")
  : > "$MOCK/log"
  answers SLEEP
  set -m
  DEMIARCH_DISPLAY_CONFIRM_SECONDS=30 bash "$display" reset >/dev/null 2>&1 &
  pid=$!
  wait_for_countdown || bad "SIG$sig: countdown question never appeared (reset)"
  dropped=$([[ -e $saved ]] && echo no || echo yes)
  kill -"$sig" "$pid"; wait "$pid"; rc=$?
  set +m
  sleep 0.3
  check "SIG$sig during the countdown of a reset exits promptly (status $rc), display.lua dropped meanwhile: $dropped" \
    '[[ $dropped == yes && ( $rc == 143 || $rc == 130 || $rc == 129 ) ]]'
  check "SIG$sig during the countdown of a reset closes the countdown question" '[[ -z $(countdown_pids) ]]'
  check "SIG$sig during the countdown of a reset restores display.lua and reloads" \
    '[[ -e $saved && $(cat "$saved") == "$before" ]] && [[ $(grep -c "^reload$" "$MOCK/log") == 2 ]]'
  check "SIG$sig during the countdown of a reset leaks no temp file" '[[ $(temp_files) == 0 ]]'
done

# A reset stopped while a monitor has no saved choice puts back how that monitor looked.
reset_state; answers Keep
bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
answers SLEEP
DEMIARCH_DISPLAY_CONFIRM_SECONDS=30 bash "$display" reset >/dev/null 2>&1 &
pid=$!
wait_for_countdown || bad "countdown question never appeared (reset, unsaved monitor)"
kill -TERM "$pid"; wait "$pid"
check "SIGTERM during a reset puts back an unsaved monitor's mode and scale (eDP-1)" \
  '[[ $(jq -r ".[1] | \"\(.width)x\(.height) \(.scale)\""  "$MOCK/monitors.json") == "1920x1080 1.25" ]] && grep -q "^-- display: DP-1$" "$saved" && [[ $(temp_files) == 0 ]]' 

# Normal answers still settle the change and leave nothing behind.
reset_state; answers Keep
bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1
check "Keep still saves and leaks no temp file" '[[ -e $saved ]] && [[ $(temp_files) == 0 ]]'
answers Revert
bash "$display" reset >/dev/null 2>&1
check "Revert of a reset still restores display.lua and leaks no temp file" '[[ -e $saved ]] && [[ $(temp_files) == 0 ]]'

# The lock belongs to the interactive menu only.
reset_state
answers SLEEP
bash "$display" >/dev/null 2>&1 &
menu_pid=$!
for (( i = 0; i < 100; i++ )); do grep -q -- "-p Monitor" "$MOCK/rofi-args" && break; sleep 0.05; done
bash "$display" >/dev/null 2>&1; second=$?
check "a second menu while one is open exits without opening another" \
  '[[ $second == 0 && $(grep -c -- "-p Monitor" "$MOCK/rofi-args") == 1 ]]'
out=$(timeout 5 bash "$display" list); rc=$?
check "display.sh list works while the menu holds the lock" \
  '[[ $rc == 0 && $out == "$both_monitors" ]]'
out=$(timeout 5 bash "$display" resolutions DP-1); rc=$?
check "display.sh resolutions works while the menu holds the lock" '[[ $rc == 0 && -n $out ]]'
kill "$menu_pid" 2>/dev/null; pkill -f "^sleep 30$" 2>/dev/null; wait "$menu_pid" 2>/dev/null

# Disabled monitors are left out.
reset_state
jq '. + [{"name": "HDMI-A-1", "disabled": true, "width": 1280, "height": 720, "refreshRate": 60.0,
         "x": 0, "y": 0, "scale": 1.0, "transform": 0, "availableModes": ["1280x720@60.00Hz"]}]' \
  "$MOCK/monitors.initial.json" > "$MOCK/monitors.json"
check "a monitor with disabled: true is left out of list" '! bash "$display" list | grep -q HDMI-A-1 && [[ $(bash "$display" list | wc -l) == 2 ]]'
answers Back
bash "$display" >/dev/null 2>&1
check "a monitor with disabled: true is left out of the menu's monitor picker" '! grep -q HDMI-A-1 "$MOCK/rofi-args"'

# Xft.dpi follows scale changes (demiArch #110): the first monitor is DP-1 (scale 1 at first).
xrdb_log() { tr '\n' '|' < "$MOCK/xrdb-log"; }
reset_state; answers Keep
bash "$display" apply DP-1 3840x2160@120.00 1.5 >/dev/null 2>&1
check "a kept scale change syncs Xft.dpi (DP-1 at 1.5: 144)" '[[ $(xrdb_log) == "xrdb -merge < Xft.dpi: 144 |" ]]'
reset_state; answers Revert
bash "$display" apply DP-1 1920x1080@60.00 2 >/dev/null 2>&1
check "a reverted scale change syncs Xft.dpi when applied (192) and when put back (96)" \
  '[[ $(xrdb_log) == "xrdb -merge < Xft.dpi: 192 |xrdb -merge < Xft.dpi: 96 |" ]]'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
