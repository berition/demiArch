#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the optical S/PDIF (IEC958) default-output fix (demiArch #78):
#   - the WirePlumber drop-in lowers priority.session and priority.driver on
#     alsa_output.*iec958* sinks and never disables IEC958;
#   - the pipewire module links it to ~/.config/wireplumber/wireplumber.conf.d/ and runs
#     desktop_pipewire_setup;
#   - the recovery step, with mocked pactl / wpctl / systemctl (and runuser when run as root):
#       (a) a session stuck on an IEC958 default moves off it, and WirePlumber is restarted once;
#       (b) a session already on analog is left alone;
#       (c) no session (headless, install, chroot) exits 0 quickly and touches nothing;
#       (d) an IEC958 default picked by hand is kept.
# Everything runs in a temporary HOME with a fake /run/user. No sound server is needed.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
dropin=$repo/desktops/shared/wireplumber/50-demiarch-audio-priority.conf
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

# ─────────────────────────────────────────────────────────── the drop-in and the module ──
dropin_rules_ok() {
  [[ -f $dropin ]] || return 1
  python3 - "$dropin" <<'PY'
import re, sys
text = open(sys.argv[1]).read()
body = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
assert "monitor.alsa.rules" in body, "rules section"
assert re.search(r'node\.name\s*=\s*"~alsa_output\.\*iec958\*"', body), "matches alsa_output.*iec958*"
assert "update-props" in body, "updates properties"
for prop in ("priority.session", "priority.driver"):
    m = re.search(prop.replace(".", r"\.") + r"\s*=\s*(\d+)", body)
    assert m, prop + " is set"
    assert int(m.group(1)) < 1000, prop + " is lowered (%s)" % m.group(1)
assert "disabled" not in body and "node.disabled" not in body, "IEC958 is not disabled"
assert "iec958" in body
PY
}

# When WirePlumber is installed, it has to parse the drop-in as SPA-JSON.
dropin_parses_with_wireplumber() {
  command -v wireplumber >/dev/null 2>&1 || { echo "    (wireplumber not installed, parse check skipped)"; return 0; }
  command -v dbus-run-session >/dev/null 2>&1 || return 0
  local cfg=$work/wp home=$work/wphome
  mkdir -p "$cfg/wireplumber.conf.d" "$home"
  cp "$dropin" "$cfg/wireplumber.conf.d/"
  printf 'wireplumber.profiles = { main = { support.dbus = disabled support.reserve-device = disabled } }\n' > "$cfg/wireplumber.conf"
  local out
  out=$(HOME=$home XDG_CONFIG_HOME=$home/.config WIREPLUMBER_CONFIG_DIR=$cfg \
    timeout 8 dbus-run-session -- wireplumber 2>&1)
  ! grep -qiE "(syntax|parse) error|failed to (load|parse).*50-demiarch" <<< "$out" || { echo "$out"; return 1; }
}

module_links_dropin() {
  grep -qx 'setup="desktop_pipewire_setup"' "$conf" || return 1
  grep -q 'links="[^"]*desktops/shared/wireplumber/50-demiarch-audio-priority.conf:~/.config/wireplumber/wireplumber.conf.d/50-demiarch-audio-priority.conf' "$conf"
}

# ──────────────────────────────────────────────────────────────────── mocked session ──
me=$(id -un)
stubs=$work/stubs
mkdir -p "$stubs"

# pactl / wpctl / systemctl keep a tiny state in $AUDIO: default (sink name), profile, log.
cat > "$stubs/pactl" <<'EOF'
#!/bin/bash
echo "pactl $*" >> "$AUDIO/log"
case "$*" in
  "get-default-sink") cat "$AUDIO/default" ;;
  "--format=json list cards")
    p=$(cat "$AUDIO/profile")
    if [[ $p == *iec958* ]]; then avail=yes; else avail=yes; fi
    printf '[{"name":"alsa_card.pci-0000_00_1f.3","active_profile":"%s","profiles":{"output:analog-stereo+input:analog-stereo":{"available":"%s","priority":6500},"output:iec958-stereo+input:analog-stereo":{"available":"yes","priority":5500},"off":{"available":"yes","priority":0}}}]' "$p" "$avail" ;;
  "--format=json list sinks")
    if [[ $(cat "$AUDIO/profile") == *iec958* ]]; then
      echo '[{"name":"alsa_output.pci-0000_00_1f.3.iec958-stereo"}]'
    else
      echo '[{"name":"alsa_output.pci-0000_00_1f.3.analog-stereo"},{"name":"alsa_output.pci-0000_00_1f.3.iec958-stereo"}]'
    fi ;;
  set-card-profile\ *)
    echo "$3" > "$AUDIO/profile"
    [[ $3 == output:analog* && $(cat "$AUDIO/default") == *iec958* ]] && echo alsa_output.pci-0000_00_1f.3.analog-stereo > "$AUDIO/default"
    ;;
  set-default-sink\ *) echo "$2" > "$AUDIO/default" ;;
esac
exit 0
EOF
cat > "$stubs/wpctl" <<'EOF'
#!/bin/bash
echo "wpctl $*" >> "$AUDIO/log"
case "$*" in
  "inspect @DEFAULT_AUDIO_SINK@") printf '  * node.name = "%s"\n' "$(cat "$AUDIO/default")" ;;
  "clear-default 0") : ;;
esac
exit 0
EOF
cat > "$stubs/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$AUDIO/log"
exit 0
EOF
# runuser -u USER -- CMD...: run CMD (the test only reaches this when it runs as root).
cat > "$stubs/runuser" <<'EOF'
#!/bin/bash
echo "runuser $*" >> "$AUDIO/log"
while (( $# )) && [[ $1 != -- ]]; do shift; done
shift
exec "$@"
EOF
chmod +x "$stubs"/*

# audio_case DEFAULT PROFILE SESSION(yes/no): fresh home, linked drop-in, state.
audio_case() {
  AUDIO=$work/case.$RANDOM$RANDOM
  export AUDIO
  mkdir -p "$AUDIO/home/.config/wireplumber/wireplumber.conf.d" "$AUDIO/run/$(id -u)"
  ln -s "$dropin" "$AUDIO/home/.config/wireplumber/wireplumber.conf.d/50-demiarch-audio-priority.conf"
  echo "$1" > "$AUDIO/default"
  echo "$2" > "$AUDIO/profile"
  : > "$AUDIO/log"
  if [[ $3 == yes ]]; then
    python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.close()' \
      "$AUDIO/run/$(id -u)/bus" || return 1
  fi
}

# run_setup [ENV...]: desktop_pipewire_setup as the account, bounded so a hang fails the test.
run_setup() {
  timeout 60 env PATH="$stubs:$PATH" HOME="$AUDIO/home" USER="$me" LOGNAME="$me" \
    DEMIARCH_USER="$me" DEMIARCH_RUN_USER_ROOT="$AUDIO/run" DEMIARCH_ROOT="$repo" "$@" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_pipewire_setup' \
    > "$AUDIO/out" 2>&1 < /dev/null
}

stuck_on_iec958_moves_off_it() {
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:iec958-stereo+input:analog-stereo yes || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  [[ $(cat "$AUDIO/default") == alsa_output.pci-0000_00_1f.3.analog-stereo ]] || { cat "$AUDIO/out" "$AUDIO/log"; return 1; }
  grep -q '^systemctl --user restart wireplumber.service$' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
  # a second run (the next update) does not restart WirePlumber again and changes nothing
  : > "$AUDIO/log"
  run_setup || return 1
  ! grep -q 'restart wireplumber' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
  [[ $(cat "$AUDIO/default") == alsa_output.pci-0000_00_1f.3.analog-stereo ]]
}

# The default is IEC958 while the card is on analog (WirePlumber picked the IEC958 sink):
# the default is cleared / moved to the analog sink.
stuck_default_on_analog_card_moves_off_it() {
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:analog-stereo+input:analog-stereo yes || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  if [[ $(cat "$AUDIO/default") == *iec958* ]]; then
    # clear-default alone does nothing in the mock; the fallback sets the analog sink
    grep -q '^pactl set-default-sink alsa_output.pci-0000_00_1f.3.analog-stereo$' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
  fi
  ! grep -q 'set-card-profile' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
  grep -qE '^(wpctl clear-default 0|pactl set-default-sink )' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
}

already_on_analog_is_untouched() {
  audio_case alsa_output.pci-0000_00_1f.3.analog-stereo output:analog-stereo+input:analog-stereo yes || return 1
  run_setup || { cat "$AUDIO/out"; return 1; }
  [[ $(cat "$AUDIO/default") == alsa_output.pci-0000_00_1f.3.analog-stereo ]] || return 1
  ! grep -qE 'set-card-profile|set-default-sink|clear-default' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
}

no_session_exits_quickly() {
  local start elapsed
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:iec958-stereo+input:analog-stereo no || return 1
  start=$SECONDS
  run_setup || { cat "$AUDIO/out"; return 1; }
  elapsed=$(( SECONDS - start ))
  (( elapsed < 15 )) || return 1
  [[ ! -s $AUDIO/log ]] || { cat "$AUDIO/log"; return 1; }
  [[ $(cat "$AUDIO/default") == *iec958* ]]
}

# run as root (fake root via unshare -r): commands go through runuser and still recover.
root_run_uses_runuser() {
  unshare -r true 2>/dev/null || { echo "    (unshare -r unavailable, skipped)"; return 0; }
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:iec958-stereo+input:analog-stereo yes || return 1
  # as root, config_home reads the account's home from the passwd database: point it at the fake home
  mkdir -p "$AUDIO/roots"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$me" "$(id -u)" "$(id -g)" "$AUDIO/home" > "$AUDIO/passwd"
  cat > "$AUDIO/roots/getent" <<'EOF'
#!/bin/bash
if [[ $1 == passwd ]]; then cat "$AUDIO/passwd"; exit 0; fi
exec /usr/bin/getent "$@"
EOF
  cp "$stubs/runuser" "$AUDIO/roots/"
  chmod +x "$AUDIO/roots/getent"
  unshare -r env PATH="$AUDIO/roots:$stubs:$PATH" HOME="$AUDIO/home" USER="$me" LOGNAME="$me" \
    DEMIARCH_USER="$me" DEMIARCH_RUN_USER_ROOT="$AUDIO/run" DEMIARCH_ROOT="$repo" AUDIO="$AUDIO" \
    timeout 60 bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_pipewire_setup' \
    > "$AUDIO/out" 2>&1 < /dev/null || { cat "$AUDIO/out"; return 1; }
  grep -q "^runuser -u $me -- env -u PULSE_SERVER HOME=$AUDIO/home " "$AUDIO/log" || { cat "$AUDIO/out" "$AUDIO/log"; return 1; }
  [[ $(cat "$AUDIO/default") == *analog-stereo ]] || { cat "$AUDIO/out" "$AUDIO/log"; return 1; }
}

hand_picked_iec958_is_kept() {
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:analog-stereo+input:analog-stereo yes || return 1
  mkdir -p "$AUDIO/home/.local/state/wireplumber"
  echo 'default.configured.audio.sink=alsa_output.pci-0000_00_1f.3.iec958-stereo' > "$AUDIO/home/.local/state/wireplumber/default-nodes"
  run_setup || { cat "$AUDIO/out"; return 1; }
  [[ $(cat "$AUDIO/default") == *iec958* ]] || { cat "$AUDIO/out" "$AUDIO/log"; return 1; }
  ! grep -qE 'set-default-sink|clear-default' "$AUDIO/log" || { cat "$AUDIO/log"; return 1; }
}

dry_run_changes_nothing() {
  audio_case alsa_output.pci-0000_00_1f.3.iec958-stereo output:iec958-stereo+input:analog-stereo yes || return 1
  run_setup DEMIARCH_DRY_RUN=1 || { cat "$AUDIO/out"; return 1; }
  [[ ! -s $AUDIO/log ]] || { cat "$AUDIO/log"; return 1; }
}

setup_never_fails() {
  # pactl that fails at everything: the step still returns 0
  audio_case alsa_output.x.iec958-stereo output:iec958-stereo yes || return 1
  printf '#!/bin/sh\nexit 1\n' > "$AUDIO/pactl-bad"
  mkdir -p "$AUDIO/bad" && cp "$stubs"/* "$AUDIO/bad/" && cp "$AUDIO/pactl-bad" "$AUDIO/bad/pactl"
  timeout 60 env PATH="$AUDIO/bad:$PATH" HOME="$AUDIO/home" USER="$me" DEMIARCH_USER="$me" \
    DEMIARCH_RUN_USER_ROOT="$AUDIO/run" DEMIARCH_ROOT="$repo" AUDIO="$AUDIO" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_pipewire_setup' \
    > "$AUDIO/out" 2>&1 < /dev/null
}

check "drop-in: lowers priority.session and priority.driver on alsa_output.*iec958*, IEC958 stays enabled" dropin_rules_ok
check "drop-in: WirePlumber parses it (when installed)" dropin_parses_with_wireplumber
check "pipewire module: links the drop-in to ~/.config/wireplumber/wireplumber.conf.d/ and runs desktop_pipewire_setup" module_links_dropin
check "recovery (a): a session stuck on an IEC958 default moves to analog and restarts WirePlumber once" stuck_on_iec958_moves_off_it
check "recovery (a): an IEC958 default on an analog card moves to the analog sink" stuck_default_on_analog_card_moves_off_it
check "recovery (b): a session already on analog is left alone" already_on_analog_is_untouched
check "recovery (c): no session exits 0 quickly and touches nothing" no_session_exits_quickly
check "recovery: a root run goes through runuser and recovers" root_run_uses_runuser
check "recovery: an IEC958 default picked by hand is kept" hand_picked_iec958_is_kept
check "recovery: a dry run changes nothing" dry_run_changes_nothing
check "recovery: failing audio tools never fail the install or update" setup_never_fails

echo "  $passed passed, $failed failed"
(( failed == 0 ))
