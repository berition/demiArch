#!/bin/bash
# Verify the Bluetooth hardware-volume WirePlumber drop-in:
#   - the WirePlumber drop-in disables bluez5.enable-hw-volume in monitor.bluez.properties
#     without forcing a fixed volume or disabling device.restore-routes;
#   - WirePlumber parses the drop-in as SPA-JSON when installed;
#   - the pipewire module links it to ~/.config/wireplumber/wireplumber.conf.d/ and runs
#     desktop_pipewire_setup;
#   - desktop_pipewire_setup restarts WirePlumber once on an existing install that already has
#     the IEC958 marker, restarts only once when both drop-ins are new, does not restart on a
#     subsequent update, and is a no-op with no session or during a dry run.
set -u
shopt -s nullglob

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
iec_dropin=$repo/desktops/shared/wireplumber/50-demiarch-audio-priority.conf
bt_dropin=$repo/desktops/shared/wireplumber/80-demiarch-bluetooth-volume.conf
conf=$repo/packages/pipewire.conf

passed=0
failed=0

check() {
  local name=$1; shift
  if "$@"; then
    echo "  PASS  $name"
    passed=$((passed + 1))
  else
    echo "  FAIL  $name"
    failed=$((failed + 1))
  fi
}

dropin_content_ok() {
  [[ -f $bt_dropin ]] || return 1
  python3 - "$bt_dropin" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
clean = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
assert re.search(r"monitor\.bluez\.properties\s*=\s*\{[^}]*bluez5\.enable-hw-volume\s*=\s*false\b", clean, re.S), clean
assert "default-sink-volume" not in clean, "should not force a fixed default volume"
assert "restore-routes" not in clean, "should not override device.restore-routes"
PY
}

dropin_parses_with_wireplumber() {
  command -v wireplumber >/dev/null 2>&1 || { echo "    (wireplumber not installed, parse check skipped)"; return 0; }
  local cfg=$work/wp-cfg home=$work/wp-home out
  mkdir -p "$cfg/wireplumber.conf.d" "$home"
  cp "$bt_dropin" "$cfg/wireplumber.conf.d/"
  printf 'wireplumber.profiles = { main = { support.dbus = disabled support.reserve-device = disabled } }
' > "$cfg/wireplumber.conf"
  out=$(HOME=$home XDG_CONFIG_HOME=$home/.config WIREPLUMBER_CONFIG_DIR=$cfg     timeout 8 dbus-run-session -- wireplumber 2>&1)
  ! grep -qiE 'failed to parse|syntax error|unexpected token' <<< "$out" || { echo "$out"; return 1; }
}

module_links_dropin() {
  grep -qx 'setup="desktop_pipewire_setup"' "$conf" || return 1
  grep -q 'links="[^"]*desktops/shared/wireplumber/80-demiarch-bluetooth-volume.conf:~/.config/wireplumber/wireplumber.conf.d/80-demiarch-bluetooth-volume.conf' "$conf"
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
stubs=$work/stubs
mkdir -p "$stubs"
me=$(id -un)

cat > "$stubs/pactl" <<'EOF'
#!/bin/bash
echo "pactl $*" >> "$AUDIO/log"
case "$1" in
  get-default-sink) echo "alsa_output.pci-0000_00_1f.3.analog-stereo" ;;
  *) exit 0 ;;
esac
EOF

cat > "$stubs/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$AUDIO/log"
exit 0
EOF

chmod +x "$stubs"/*

bt_case() {
  local link_iec=$1 link_bt=$2 session=$3
  AUDIO=$work/case.$RANDOM$RANDOM
  export AUDIO
  mkdir -p "$AUDIO/home/.config/wireplumber/wireplumber.conf.d" "$AUDIO/run/$(id -u)"
  if [[ $link_iec == yes ]]; then
    ln -s "$iec_dropin" "$AUDIO/home/.config/wireplumber/wireplumber.conf.d/50-demiarch-audio-priority.conf"
  fi
  if [[ $link_bt == yes ]]; then
    ln -s "$bt_dropin" "$AUDIO/home/.config/wireplumber/wireplumber.conf.d/80-demiarch-bluetooth-volume.conf"
  fi
  : > "$AUDIO/log"
  if [[ $session == yes ]]; then
    python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.close()'       "$AUDIO/run/$(id -u)/bus" || return 1
  fi
}

run_setup() {
  timeout 60 env PATH="$stubs:$PATH" HOME="$AUDIO/home" USER="$me" LOGNAME="$me"     DEMIARCH_USER="$me" DEMIARCH_RUN_USER_ROOT="$AUDIO/run" DEMIARCH_ROOT="$repo" "$@"     bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_pipewire_setup'     > "$AUDIO/out" 2>&1 < /dev/null
}

existing_install_restarts_wireplumber_once() {
  local count
  bt_case yes yes yes || return 1
  mkdir -p "$AUDIO/home/.local/state/demiarch"
  : > "$AUDIO/home/.local/state/demiarch/audio-iec958-wireplumber-restarted"
  run_setup || { cat "$AUDIO/out"; return 1; }
  count=$(grep -c '^systemctl --user restart wireplumber.service$' "$AUDIO/log" || true)
  [[ $count -eq 1 ]] || { cat "$AUDIO/log"; return 1; }
  [[ -e $AUDIO/home/.local/state/demiarch/audio-bt-volume-wireplumber-restarted ]] || return 1
  # Second run (next update) does not restart WirePlumber again.
  : > "$AUDIO/log"
  run_setup || { cat "$AUDIO/out"; return 1; }
  ! grep -q 'restart wireplumber' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
}

both_dropins_new_restarts_wireplumber_only_once() {
  local count
  bt_case yes yes yes || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  count=$(grep -c '^systemctl --user restart wireplumber.service$' "$AUDIO/log" || true)
  [[ $count -eq 1 ]] || { cat "$AUDIO/log"; return 1; }
  [[ -e $AUDIO/home/.local/state/demiarch/audio-iec958-wireplumber-restarted ]] || return 1
  [[ -e $AUDIO/home/.local/state/demiarch/audio-bt-volume-wireplumber-restarted ]] || return 1
}

no_session_is_noop() {
  bt_case yes yes no || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  [[ ! -s $AUDIO/log ]] || { cat "$AUDIO/log"; return 1; }
  [[ ! -e $AUDIO/home/.local/state/demiarch/audio-bt-volume-wireplumber-restarted ]]
}

dry_run_is_noop() {
  bt_case yes yes yes || return 1
  run_setup DEMIARCH_DRY_RUN=1 || { cat "$AUDIO/out"; return 1; }
  [[ ! -s $AUDIO/log ]] || { cat "$AUDIO/log"; return 1; }
  [[ ! -e $AUDIO/home/.local/state/demiarch/audio-bt-volume-wireplumber-restarted ]]
}

check "drop-in: disables bluez5.enable-hw-volume without forcing a fixed volume" dropin_content_ok
check "drop-in: WirePlumber parses it (when installed)" dropin_parses_with_wireplumber
check "pipewire module: links the Bluetooth volume drop-in and runs desktop_pipewire_setup" module_links_dropin
check "update: existing install with IEC958 marker restarts WirePlumber once for Bluetooth drop-in" existing_install_restarts_wireplumber_once
check "fresh install: both new drop-ins trigger only a single WirePlumber restart" both_dropins_new_restarts_wireplumber_only_once
check "no session: exits 0 and touches nothing" no_session_is_noop
check "dry run: changes nothing" dry_run_is_noop

echo "  $passed passed, $failed failed"
(( failed == 0 ))
