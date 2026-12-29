#!/usr/bin/env bash
# Tests for sound outputs on other card profiles (demiArch #605): listing HDMI outputs while
# the card is on analog, switching profile on pick, the saved choice, automatic HDMI, USB and
# Bluetooth defaults left alone, IEC958 left alone, sink-only fallback, HDMI loss and return
# during a session, and moving playback streams after a switch. Mocked pactl, no audio server.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
sound=$repo/desktops/shared/hypr/sound.py
passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$((passed + 1))
  else printf '  FAIL  %s\n' "$name"; failed=$((failed + 1)); fi
}

work=$(mktemp -d)
trap 'rm -rf "$work"; pkill -f "$work/pactl subscribe" 2>/dev/null' EXIT
export MOCK_AUDIO=$work/audio
mkdir -p "$MOCK_AUDIO" "$work/state" "$work/run"
export XDG_STATE_HOME=$work/state XDG_RUNTIME_DIR=$work/run
mock=$work/pactl
cat > "$mock" <<'MOCK'
#!/usr/bin/env python3
# Mock pactl for the sound output tests (#605). State lives in $MOCK_AUDIO.
import json, os, sys, time
d = os.environ["MOCK_AUDIO"]
def rd(n, default):
    try:
        return json.load(open(os.path.join(d, n)))
    except Exception:
        return default
def wr(n, v):
    json.dump(v, open(os.path.join(d, n), "w"))
args = sys.argv[1:]
with open(os.path.join(d, "calls"), "a") as fh:
    fh.write(" ".join(args) + "\n")
st = rd("state", {})
CARD = "alsa_card.pci-0000_00_1f.3"
PFX = "alsa_output.pci-0000_00_1f.3."
def profiles():
    hdmi = st.get("hdmi", "available")
    return {
        "output:analog-stereo+input:analog-stereo": {"sinks": 1, "sources": 1, "priority": 6500, "available": "yes"},
        "output:iec958-stereo+input:analog-stereo": {"sinks": 1, "sources": 1, "priority": 5500, "available": "yes"},
        "output:hdmi-stereo+input:analog-stereo": {"sinks": 1, "sources": 1, "priority": 5900, "available": "yes" if hdmi == "available" else "no"},
        "output:hdmi-surround+input:analog-stereo": {"sinks": 1, "sources": 1, "priority": 800, "available": "yes" if hdmi == "available" else "no"},
        "output:hdmi-stereo-extra1+input:analog-stereo": {"sinks": 1, "sources": 1, "priority": 5700, "available": "yes" if st.get("hdmi2") == "available" else "no"},
        "input:analog-stereo": {"sinks": 0, "sources": 1, "priority": 65, "available": "yes"},
        "off": {"sinks": 0, "sources": 0, "priority": 0, "available": "yes"},
    }
def card():
    ports = [
        {"name": "analog-output-lineout", "description": "Line Out", "availability": st.get("analog", "not available"),
         "profiles": ["output:analog-stereo+input:analog-stereo", "output:analog-stereo"]},
        {"name": "analog-input-mic", "description": "Microphone", "availability": "not available", "profiles": ["input:analog-stereo"]},
        {"name": "iec958-stereo-output", "description": "Digital Output (S/PDIF)", "availability": "unknown", "profiles": ["output:iec958-stereo+input:analog-stereo"]},
        {"name": "hdmi-output-0", "description": "HDMI / DisplayPort", "availability": st.get("hdmi", "available"),
         "properties": {"device.product.name": "Test Monitor"},
         "profiles": ["output:hdmi-stereo+input:analog-stereo", "output:hdmi-surround+input:analog-stereo"]},
        {"name": "hdmi-output-1", "description": "HDMI / DisplayPort 2", "availability": st.get("hdmi2", "not available"),
         "profiles": ["output:hdmi-stereo-extra1+input:analog-stereo"]},
    ]
    return {"index": 42, "name": CARD, "profiles": profiles(), "active_profile": st["profile"], "ports": ports}
def _out():
    prof = st["profile"]
    if prof.startswith("output:"):
        return prof[7:].split("+")[0]
    return ""
def sinks():
    res = []
    if _out():
        res.append({"index": 50, "name": PFX + _out(), "description": "Built-in Audio " + _out()})
    if st.get("usb"):
        res.append({"index": 60, "name": "alsa_output.usb-Generic_USB_Audio-00.analog-stereo", "description": "USB Audio"})
    if st.get("bt"):
        res.append({"index": 70, "name": "bluez_output.00_11_22_33_44_55.1", "description": "BT"})
    return res
if args == ["subscribe"]:
    while True:
        time.sleep(0.3)
        ev = os.path.join(d, "event")
        if os.path.exists(ev):
            os.remove(ev)
            print("Event 'change' on card #42", flush=True)
if args == ["info"]:
    print("Default Sink: " + st.get("default", "")); sys.exit(0)
if args == ["get-default-sink"]:
    print(st.get("default", "")); sys.exit(0)
if args == ["get-default-source"]:
    print("alsa_input.pci"); sys.exit(0)
if args[:3] == ["-f", "json", "list"]:
    kind = args[3]
    if kind == "cards":
        if st.get("nocards"):
            sys.exit(1)
        print(json.dumps([card()])); sys.exit(0)
    if kind == "sinks":
        print(json.dumps(sinks())); sys.exit(0)
    if kind in ("sources", "sink-inputs"):
        print("[]"); sys.exit(0)
if args[:2] == ["list", "sinks"]:
    for s in sinks():
        print(f"{s['index']}\t{s['name']}\tPipeWire\ts16le\tRUNNING")
    sys.exit(0)
if args[:2] == ["list", "sink-inputs"]:
    for i, sk in rd("streams", {}).items():
        print(f"{i}\t{sk}\t1\tprotocol")
    sys.exit(0)
if args[0] == "set-card-profile":
    st["profile"] = args[2]
    if _out():
        st["default"] = PFX + _out()
    wr("state", st); sys.exit(0)
if args[0] == "set-default-sink":
    st["default"] = args[1]; wr("state", st); sys.exit(0)
if args[0] == "move-sink-input":
    streams = rd("streams", {})
    streams[args[1]] = args[2]
    wr("streams", streams); sys.exit(0)
sys.exit(0)
MOCK
chmod +x "$mock"
export PACTL_BIN=$mock
PFX=alsa_output.pci-0000_00_1f.3.
CHOICE=$XDG_STATE_HOME/demiarch/sound-output.json

setup() { # PROFILE DEFAULT [JSON-EXTRA]
  printf '{"profile":"%s","default":"%s"%s}' "$1" "$2" "${3:-}" > "$MOCK_AUDIO/state"
  echo '{}' > "$MOCK_AUDIO/streams"
  : > "$MOCK_AUDIO/calls"
  rm -f "$CHOICE" "$XDG_STATE_HOME/demiarch/sound-output.log"
}
state_get() { python3 -c "import json,sys; print(json.load(open('$MOCK_AUDIO/state')).get(sys.argv[1], ''))" "$1"; }
saved() { python3 -c "import json; d=json.load(open('$CHOICE')); print(d.get('card','') + ' ' + d.get('output','') + ' ' + d.get('sink',''))" 2>/dev/null; }
streams() { cat "$MOCK_AUDIO/streams"; }
py() { PYTHONDONTWRITEBYTECODE=1 python3 "$sound" "$@"; }
load='import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location("sound", sys.argv[1]); s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
s.STREAM_RECHECK_SECONDS = 0'

listing_offers_hdmi() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  py --dump > "$work/dump.json" || return 1
  python3 - "$work/dump.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
names = [s["name"] for s in d["sinks"]]
desc = [s["description"] for s in d["sinks"]]
assert "profile:alsa_card.pci-0000_00_1f.3::output:hdmi-stereo+input:analog-stereo" in names, names
assert any("HDMI" in x and "Test Monitor" in x for x in desc), desc
assert not any("surround" in n for n in names), names
assert not any("iec958" in n for n in names), names
assert not any("extra1" in n for n in names), names
assert len([n for n in names if n.startswith("profile:")]) == 1, names
PY
}

pick_switches_profile_and_moves_streams() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  echo "{\"7\": \"${PFX}analog-stereo\", \"8\": \"${PFX}analog-stereo\"}" > "$MOCK_AUDIO/streams"
  python3 - "$sound" <<PY || return 1
$load
r = s.choose_output("profile:alsa_card.pci-0000_00_1f.3::output:hdmi-stereo+input:analog-stereo")
assert r["ok"], r
PY
  [[ $(state_get profile) == output:hdmi-stereo+input:analog-stereo ]] || return 1
  [[ $(state_get default) == ${PFX}hdmi-stereo ]] || return 1
  grep -q '^set-card-profile alsa_card.pci-0000_00_1f.3 output:hdmi-stereo+input:analog-stereo$' "$MOCK_AUDIO/calls" || return 1
  grep -q "^move-sink-input 7 ${PFX}hdmi-stereo$" "$MOCK_AUDIO/calls" || { cat "$MOCK_AUDIO/calls"; return 1; }
  grep -q "^move-sink-input 8 ${PFX}hdmi-stereo$" "$MOCK_AUDIO/calls" || return 1
  [[ $(saved) == "alsa_card.pci-0000_00_1f.3 hdmi-stereo ${PFX}hdmi-stereo" ]] || { saved; return 1; }
}

late_stream_is_moved_on_recheck() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  python3 - "$sound" "$MOCK_AUDIO" <<'PY' || return 1
import importlib.util, json, os, sys, threading
spec = importlib.util.spec_from_file_location("sound", sys.argv[1]); s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
d = sys.argv[2]
def late():
    json.dump({"9": "alsa_output.pci-0000_00_1f.3.analog-stereo"}, open(os.path.join(d, "streams"), "w"))
threading.Timer(0.2, late).start()
r = s.choose_output("profile:alsa_card.pci-0000_00_1f.3::output:hdmi-stereo+input:analog-stereo", recheck=0.6)
assert r["ok"], r
assert json.load(open(os.path.join(d, "streams")))["9"] == "alsa_output.pci-0000_00_1f.3.hdmi-stereo"
PY
}

cycle_includes_profile_outputs() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo ',"analog":"available"'
  python3 - "$sound" <<PY || return 1
$load
ok, msg = s.cycle_output()
assert ok, msg
assert "HDMI" in msg, msg
PY
  [[ $(state_get profile) == output:hdmi-stereo+input:analog-stereo ]] || return 1
  python3 - "$sound" <<PY || return 1
$load
ok, msg = s.cycle_output()
assert ok, msg
PY
  [[ $(state_get profile) == output:analog-stereo+input:analog-stereo ]] || { state_get profile; return 1; }
  [[ $(saved) == *" analog-stereo "* ]] || { saved; return 1; }
}

auto_hdmi_when_analog_disconnected() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  py --reconcile > "$work/rec" || return 1
  [[ $(state_get default) == ${PFX}hdmi-stereo ]] || { cat "$work/rec"; return 1; }
  [[ -z $(saved) ]] || return 1
  grep -q 'HDMI preferred' "$XDG_STATE_HOME/demiarch/sound-output.log" || return 1
  : > "$MOCK_AUDIO/calls"
  py --reconcile >/dev/null || return 1
  ! grep -q '^set-card-profile' "$MOCK_AUDIO/calls" || return 1
}

no_auto_when_analog_connected() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo ',"analog":"available"'
  py --reconcile >/dev/null || return 1
  [[ $(state_get profile) == output:analog-stereo+input:analog-stereo ]]
}

saved_analog_choice_is_respected() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  mkdir -p "$XDG_STATE_HOME/demiarch"
  echo "{\"card\":\"alsa_card.pci-0000_00_1f.3\",\"output\":\"analog-stereo\",\"sink\":\"${PFX}analog-stereo\"}" > "$CHOICE"
  py --reconcile >/dev/null || return 1
  [[ $(state_get profile) == output:analog-stereo+input:analog-stereo ]]
}

saved_hdmi_choice_restored_after_revert() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo ',"analog":"available"'
  mkdir -p "$XDG_STATE_HOME/demiarch"
  echo "{\"card\":\"alsa_card.pci-0000_00_1f.3\",\"output\":\"hdmi-stereo\",\"sink\":\"${PFX}hdmi-stereo\"}" > "$CHOICE"
  echo "{\"3\": \"${PFX}analog-stereo\"}" > "$MOCK_AUDIO/streams"
  py --reconcile >/dev/null || return 1
  [[ $(state_get default) == ${PFX}hdmi-stereo ]] || return 1
  grep -q "^move-sink-input 3 ${PFX}hdmi-stereo$" "$MOCK_AUDIO/calls" || return 1
  [[ $(saved) == *" hdmi-stereo "* ]]
}

usb_and_bluetooth_defaults_untouched() {
  setup output:analog-stereo+input:analog-stereo alsa_output.usb-Generic_USB_Audio-00.analog-stereo ',"usb":true'
  py --reconcile >/dev/null || return 1
  [[ $(state_get default) == alsa_output.usb-Generic_USB_Audio-00.analog-stereo ]] || return 1
  [[ $(state_get profile) == output:analog-stereo+input:analog-stereo ]] || return 1
  setup output:analog-stereo+input:analog-stereo bluez_output.00_11_22_33_44_55.1 ',"bt":true'
  py --reconcile >/dev/null || return 1
  [[ $(state_get default) == bluez_output.00_11_22_33_44_55.1 ]]
}

iec958_left_alone() {
  setup output:iec958-stereo+input:analog-stereo ${PFX}iec958-stereo
  py --reconcile >/dev/null || return 1
  [[ $(state_get profile) == output:iec958-stereo+input:analog-stereo ]] || return 1
  py --dump > "$work/dump.json" || return 1
  ! grep -q 'profile:[^"]*iec958' "$work/dump.json"
}

fallback_without_card_data() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo ',"nocards":true'
  py --dump > "$work/dump.json" || return 1
  python3 -c "import json; d=json.load(open('$work/dump.json')); assert d['available']; assert [s['name'] for s in d['sinks']] == ['${PFX}analog-stereo'], d['sinks']" || return 1
  py --reconcile | grep -q 'card data unavailable' || return 1
  bash "$repo/desktops/shared/hypr/sound.sh" status | grep -q 'Card data: unavailable'
}

status_reports_state() {
  setup output:analog-stereo+input:analog-stereo ${PFX}analog-stereo
  local out
  out=$(bash "$repo/desktops/shared/hypr/sound.sh" status) || return 1
  grep -q 'active profile: output:analog-stereo+input:analog-stereo' <<< "$out" || return 1
  grep -q 'output: hdmi-stereo' <<< "$out" || return 1
  grep -q 'Saved choice: none' <<< "$out" || return 1
  grep -q 'analog output: nothing connected' <<< "$out"
}

hdmi_loss_and_return_in_session() {
  setup output:hdmi-stereo+input:analog-stereo ${PFX}hdmi-stereo
  mkdir -p "$XDG_STATE_HOME/demiarch"
  echo "{\"card\":\"alsa_card.pci-0000_00_1f.3\",\"output\":\"hdmi-stereo\",\"sink\":\"${PFX}hdmi-stereo\"}" > "$CHOICE"
  unset HYPRLAND_INSTANCE_SIGNATURE
  py watch > "$work/watch.log" 2>&1 &
  local wpid=$! ok=1
  sleep 1.5
  timeout 5 env PYTHONDONTWRITEBYTECODE=1 python3 "$sound" watch || ok=0
  python3 - "$MOCK_AUDIO/state" <<'PY'
import json, sys
p = sys.argv[1]; d = json.load(open(p))
d.update(profile="output:analog-stereo+input:analog-stereo", default="alsa_output.pci-0000_00_1f.3.analog-stereo", hdmi="not available")
json.dump(d, open(p, "w"))
PY
  touch "$MOCK_AUDIO/event"; sleep 3
  [[ $(state_get profile) == output:analog-stereo+input:analog-stereo ]] || ok=0
  [[ $(saved) == *" hdmi-stereo "* ]] || ok=0
  python3 - "$MOCK_AUDIO/state" <<'PY'
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d["hdmi"] = "available"; json.dump(d, open(p, "w"))
PY
  touch "$MOCK_AUDIO/event"; sleep 4
  kill $wpid 2>/dev/null; wait $wpid 2>/dev/null
  pkill -f "$mock subscribe" 2>/dev/null
  [[ $(state_get profile) == output:hdmi-stereo+input:analog-stereo ]] || ok=0
  [[ $(state_get default) == ${PFX}hdmi-stereo ]] || ok=0
  [[ $(saved) == *" hdmi-stereo "* ]] || ok=0
  (( ok )) || { cat "$work/watch.log"; state_get profile; saved; }
  (( ok ))
}

check "listing: HDMI on another profile is offered once, with the monitor name, no surround or IEC958" listing_offers_hdmi
check "pick: switches the profile (keeping the input), sets the default, moves streams, saves the choice" pick_switches_profile_and_moves_streams
check "streams: a stream that reappears late is moved on the re-check" late_stream_is_moved_on_recheck
check "cycle-output: cycles through profile outputs and back, saving each pick" cycle_includes_profile_outputs
check "auto: HDMI is preferred when analog has nothing connected, idempotent, not saved" auto_hdmi_when_analog_disconnected
check "auto: nothing changes while analog is connected" no_auto_when_analog_connected
check "saved choice: a saved analog choice is kept" saved_analog_choice_is_respected
check "saved choice: a saved HDMI choice is restored after a revert, streams moved" saved_hdmi_choice_restored_after_revert
check "USB and Bluetooth defaults are left unchanged" usb_and_bluetooth_defaults_untouched
check "IEC958: not offered as an extra output and not switched away" iec958_left_alone
check "fallback: without card data only sinks are listed" fallback_without_card_data
check "status: prints profile, offered outputs and saved choice" status_reports_state
check "watcher: HDMI loss keeps the saved choice, HDMI return restores it" hdmi_loss_and_return_in_session

printf '%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
