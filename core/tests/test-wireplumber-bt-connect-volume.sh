#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the Bluetooth first-connect volume script (follow-up to #637):
#   - the Lua decision logic, run with lua and mocked route data:
#       no saved route volume and output at 100% inside the window -> set 50%;
#       a saved route volume -> unchanged; non-Bluetooth devices -> ignored;
#       input routes -> ignored; outside the window -> ignored; below 100% -> ignored;
#       50% is one constant and maps to 0.125 linear (cubic scale);
#   - the pipewire module links the script and its loader, and runs desktop_pipewire_setup;
#   - desktop_pipewire_setup restarts WirePlumber once when the new files are linked on an
#     existing install, and not again on the next update.
# Everything runs in a temporary HOME with mocked audio tools. No sound server is needed.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
script=$repo/desktops/shared/wireplumber/scripts/demiarch-bt-connect-volume.lua
loader=$repo/desktops/shared/wireplumber/80-demiarch-bt-connect-volume.conf
iec_dropin=$repo/desktops/shared/wireplumber/50-demiarch-audio-priority.conf
conf=$repo/packages/pipewire.conf
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

lua_logic() {
  command -v lua >/dev/null 2>&1 || { echo "    (lua not installed)"; return 1; }
  lua - "$script" <<'LUA'
local M = dofile(arg[1])
local fails = 0
local function expect(name, got, want)
  if got ~= want then
    fails = fails + 1
    print("    " .. name .. ": got " .. tostring(got) .. ", want " .. tostring(want))
  end
end
local bt = "bluez_card.00_11_22_33_44_55"
local function route(dev, dir, vols)
  return { device_name = dev, route_name = "headset-output", direction = dir, channel_volumes = vols }
end

expect("constant is 50", M.volume_percent, 50)
expect("50% cubic is 0.125 linear", math.abs(M.linear_volume(M.volume_percent) - 0.125) < 1e-9, true)
expect("no saved route, 100%, in window", M.decide(route(bt, "Output", {1.0, 1.0}), nil, 100, 101), "set")
expect("no saved route, empty stored list", M.decide(route(bt, "Output", {1.0, 1.0}), {}, 100, 100), "set")
expect("saved route volume", M.decide(route(bt, "Output", {1.0, 1.0}), {0.042875, 0.042875}, 100, 101), "ignore")
expect("saved route volume of 100% stays", M.decide(route(bt, "Output", {1.0, 1.0}), {1.0, 1.0}, 100, 101), "ignore")
expect("wired card", M.decide(route("alsa_card.pci-0000_00_1f.3", "Output", {1.0, 1.0}), nil, 100, 101), "ignore")
expect("unknown device", M.decide(route(nil, "Output", {1.0, 1.0}), nil, 100, 101), "ignore")
expect("input route", M.decide(route(bt, "Input", {1.0}), nil, 100, 101), "ignore")
expect("outside window", M.decide(route(bt, "Output", {1.0, 1.0}), nil, 100, 100 + M.window_seconds + 1), "ignore")
expect("end of window still applies", M.decide(route(bt, "Output", {1.0, 1.0}), nil, 100, 100 + M.window_seconds), "set")
expect("not tracked", M.decide(route(bt, "Output", {1.0, 1.0}), nil, nil, 100), "ignore")
expect("below 100%", M.decide(route(bt, "Output", {0.064, 0.064}), nil, 100, 101), "ignore")
expect("route key", M.route_key(bt, "headset-output"), bt .. ":output:headset-output")
os.exit(fails == 0 and 0 or 1)
LUA
}

loader_ok() {
  grep -q 'name = "demiarch-bt-connect-volume.lua", type = script/lua' "$loader" &&
  grep -qxF '    provides = custom.demiarch-bt-connect-volume' "$loader" &&
  grep -qxF '    wants = [ custom.demiarch-bt-connect-volume ]' "$loader" &&
  grep -qxF '    custom.demiarch-bt-connect-volume = optional' "$loader" &&
  grep -qxF '    custom.demiarch-bt-connect-volume.loader = required' "$loader" &&
  ! grep -q 'requires' "$loader" &&
  ! grep -q 'enable-hw-volume' "$loader" "$script"
}

module_links() {
  grep -qx 'setup="desktop_pipewire_setup"' "$conf" &&
  grep -q 'links="[^"]*desktops/shared/wireplumber/80-demiarch-bt-connect-volume.conf:~/.config/wireplumber/wireplumber.conf.d/80-demiarch-bt-connect-volume.conf' "$conf" &&
  grep -q 'links="[^"]*desktops/shared/wireplumber/scripts/demiarch-bt-connect-volume.lua:~/.local/share/wireplumber/scripts/demiarch-bt-connect-volume.lua' "$conf"
}

stubs=$work/stubs
mkdir -p "$stubs"
me=$(id -un)
cat > "$stubs/pactl" <<'EOF'
#!/bin/bash
echo "pactl $*" >> "$AUDIO/log"
case "$1" in
  get-default-sink) echo "alsa_output.pci-0000_00_1f.3.analog-stereo" ;;
esac
exit 0
EOF
cat > "$stubs/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$AUDIO/log"
exit 0
EOF
chmod +x "$stubs"/*

setup_case() {
  AUDIO=$work/case.$RANDOM$RANDOM
  export AUDIO
  mkdir -p "$AUDIO/home/.config/wireplumber/wireplumber.conf.d" \
    "$AUDIO/home/.local/share/wireplumber/scripts" "$AUDIO/home/.local/state/demiarch" \
    "$AUDIO/run/$(id -u)"
  ln -s "$iec_dropin" "$AUDIO/home/.config/wireplumber/wireplumber.conf.d/50-demiarch-audio-priority.conf"
  ln -s "$loader" "$AUDIO/home/.config/wireplumber/wireplumber.conf.d/80-demiarch-bt-connect-volume.conf"
  ln -s "$script" "$AUDIO/home/.local/share/wireplumber/scripts/demiarch-bt-connect-volume.lua"
  : > "$AUDIO/home/.local/state/demiarch/audio-iec958-wireplumber-restarted"
  : > "$AUDIO/log"
  python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.close()' \
    "$AUDIO/run/$(id -u)/bus"
}

run_setup() {
  timeout 60 env PATH="$stubs:$PATH" HOME="$AUDIO/home" USER="$me" LOGNAME="$me" \
    DEMIARCH_USER="$me" DEMIARCH_RUN_USER_ROOT="$AUDIO/run" DEMIARCH_ROOT="$repo" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_pipewire_setup' \
    > "$AUDIO/out" 2>&1 < /dev/null
}

existing_install_restarts_once() {
  local count
  setup_case || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  count=$(grep -c '^systemctl --user restart wireplumber.service$' "$AUDIO/log" || true)
  [[ $count -eq 1 ]] || { cat "$AUDIO/log" "$AUDIO/out"; return 1; }
  [[ -e $AUDIO/home/.local/state/demiarch/audio-bt-first-connect-wireplumber-restarted ]] || return 1
  : > "$AUDIO/log"
  run_setup || return 1
  ! grep -q 'restart wireplumber' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
}

check "lua: decision logic (no saved route -> 50%, saved/non-Bluetooth/outside window ignored)" lua_logic
check "loader: registers the script and leaves hardware volume alone" loader_ok
check "pipewire module: links the script and its loader" module_links
check "update: existing install restarts WirePlumber once for the new script" existing_install_restarts_once

echo "  $passed passed, $failed failed"
(( failed == 0 ))
