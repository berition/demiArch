#!/usr/bin/env bash
# Regression tests for #179: floating windows remember their position and size when switching
# to Tiling and back. Runs core/tools/mode against a mock hyprctl that tiles, floats, moves and
# resizes windows in a JSON file. No Hyprland.
#
#   core/tests/test-floating-geometry-179.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
mode_tool=$repo/tools/mode

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok() { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failed=$(( failed + 1 )); }

mkdir -p "$work/bin" "$work/home/.config/hypr"
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
# Windows in $MOCK/clients.json. Dispatches are logged to $MOCK/log and applied:
# float set/unset, resize and move (absolute, as the Lua dispatchers take them). Tiling a
# window gives it a tile geometry, as Hyprland's layout does; floating it again gives it the
# size it had when tiled, which is what #65 then replaces.
echo "hyprctl $*" >> "$MOCK/log"
if [[ ${1:-} == -j ]]; then shift; fi
case ${1:-} in
  clients) cat "$MOCK/clients.json" ;;
  monitors) cat "$MOCK/monitors.json" ;;
  dispatch)
    python3 - "$MOCK/clients.json" "${2:-}" <<'PY'
import json, re, sys
path, d = sys.argv[1], sys.argv[2]
cl = json.load(open(path))
m = re.search(r'address:(0x[0-9a-fA-F]+)', d)
c = next((c for c in cl if m and c["address"] == m.group(1)), None)
if c is not None:
    if "window.float(" in d:
        if 'action = "unset"' in d and c.get("floating"):
            c["floating"] = False
            c["at"], c["size"] = [0, 40], [1920, 992]
        elif 'action = "set"' in d and not c.get("floating"):
            c["floating"] = True
    r = re.search(r'window\.resize\(\{ x = (-?\d+), y = (-?\d+)', d)
    if r and c.get("floating"):
        c["size"] = [int(r.group(1)), int(r.group(2))]
    mv = re.search(r'window\.move\(\{ x = (-?\d+), y = (-?\d+)', d)
    if mv and c.get("floating"):
        c["at"] = [int(mv.group(1)), int(mv.group(2))]
json.dump(cl, open(path, "w"))
PY
    ;;
esac
exit 0
MOCK
chmod +x "$work/bin/hyprctl"
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/bin/pkill"
chmod +x "$work/bin/pkill"

export MOCK=$work/mock
geom_file=$work/run/demiarch/floating-geometry.json

# fresh MODE: start in MODE with an empty session.
fresh() {
  rm -rf "$MOCK" "$work/run" "$work/state" "$work/home/.local"
  mkdir -p "$MOCK" "$work/run" "$work/state/demiarch"
  printf '%s\n' "$1" > "$work/state/demiarch/desktop-mode"
  echo '[{"id":0,"x":0,"y":0,"width":1920,"height":1080,"scale":1,"transform":0,"reserved":[0,40,0,48]}]' \
    > "$MOCK/monitors.json"
  : > "$MOCK/log"
}

run_mode() {
  env PATH="$work/bin:$PATH" HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" \
    XDG_STATE_HOME="$work/state" XDG_RUNTIME_DIR="$work/run" DEMIARCH_ROOT="$repo" \
    HYPRLAND_INSTANCE_SIGNATURE=test "$mode_tool" "$@" >/dev/null 2>&1
}

# win ADDR X Y W H [extra JSON fields]
win() {
  printf '{"address":"%s","at":[%s,%s],"size":[%s,%s],"floating":true,"mapped":true,"hidden":false,"fullscreen":0,"pinned":false,"monitor":0,"workspace":{"id":1,"name":"1"},"tags":[]%s}' \
    "$1" "$2" "$3" "$4" "$5" "${6:-}"
}
clients() { printf '[%s]\n' "$(IFS=,; echo "$*")" > "$MOCK/clients.json"; }
geom() { jq -c --arg a "$1" '.[] | select(.address == $a) | [.at[0], .at[1], .size[0], .size[1], .floating]' "$MOCK/clients.json"; }
saved() { jq -c --arg a "$1" '.[$a] // empty | [.x, .y, .w, .h]' "$geom_file" 2>/dev/null; }
setgeom() {  # ADDR X Y W H: the user moves and resizes a window
  jq --arg a "$1" --argjson x "$2" --argjson y "$3" --argjson w "$4" --argjson h "$5" \
    'map(if .address == $a then .at = [$x, $y] | .size = [$w, $h] else . end)' "$MOCK/clients.json" > "$MOCK/c" \
    && mv "$MOCK/c" "$MOCK/clients.json"
}
drop() { jq --arg a "$1" 'map(select(.address != $a))' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"; }
add() { jq --argjson w "$1" '. + [$w]' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"; }

# ── round trip ───────────────────────────────────────────────────────────────────────────
fresh floating
clients "$(win 0xa1 100 120 800 600)" "$(win 0xa2 1000 300 700 500)"
run_mode tiling
if [[ $(saved 0xa1) == '[100,120,800,600]' && $(saved 0xa2) == '[1000,300,700,500]' ]]; then
  ok "switching to Tiling saves each floating window's position and size"
else bad "switching to Tiling saves each floating window's position and size ($(cat "$geom_file" 2>&1))"; fi
if [[ $(geom 0xa1) == '[0,40,1920,992,false]' ]]; then ok "switching to Tiling tiles the windows"
else bad "switching to Tiling tiles the windows ($(geom 0xa1))"; fi

run_mode floating
if [[ $(geom 0xa1) == '[100,120,800,600,true]' && $(geom 0xa2) == '[1000,300,700,500,true]' ]]; then
  ok "switching back to Floating puts the windows back where they were (#179)"
else bad "switching back to Floating puts the windows back where they were (#179) ($(geom 0xa1) $(geom 0xa2))"; fi

# ── repeated switches, moved windows, closed and new windows ─────────────────────────────
setgeom 0xa1 300 200 640 480
drop 0xa2
run_mode tiling
if [[ $(saved 0xa1) == '[300,200,640,480]' && -z $(saved 0xa2) ]]; then
  ok "leaving Floating again saves the new positions and drops closed windows"
else bad "leaving Floating again saves the new positions and drops closed windows ($(cat "$geom_file" 2>&1))"; fi
add "$(win 0xb1 0 40 1920 992 ',"floating":false')"
run_mode floating
if [[ $(geom 0xa1) == '[300,200,640,480,true]' ]]; then ok "a second round trip restores the latest positions"
else bad "a second round trip restores the latest positions ($(geom 0xa1))"; fi
# 1920x1080, bars 40 top and 48 bottom: 62% x 68% = 1190x734, centred in the work area, y = 40 + (992-734)/2 = 169.
if [[ $(geom 0xb1) == "[397,201,1190,734,true]" ]]; then
  ok "a window opened in Tiling keeps the default Floating placement, cascaded (#65)"
else bad "a window opened in Tiling keeps the default Floating placement (#65) ($(geom 0xb1))"; fi

run_mode toggle
run_mode toggle
if [[ $(geom 0xa1) == '[300,200,640,480,true]' && $(geom 0xb1) == '[397,201,1190,734,true]' ]]; then
  ok "Floating -> Tiling -> Floating -> Tiling -> Floating keeps every position"
else bad "Floating -> Tiling -> Floating -> Tiling -> Floating keeps every position ($(geom 0xa1) $(geom 0xb1))"; fi

# Negative coordinates on a monitor left of the primary one.
fresh floating
clients "$(win 0xa1 -1800 90 600 400)"
run_mode tiling; run_mode floating
if [[ $(geom 0xa1) == '[-1800,90,600,400,true]' ]]; then ok "a window on a monitor left of the primary one goes back there"
else bad "a window on a monitor left of the primary one goes back there ($(geom 0xa1))"; fi

# ── windows that are not saved ───────────────────────────────────────────────────────────
fresh floating
clients "$(win 0xa1 100 120 800 600)" \
  "$(win 0xc1 0 0 1920 1080 ',"fullscreen":2')" \
  "$(win 0xc2 0 40 1920 992 ',"fullscreen":1')" \
  "$(win 0xc3 50 50 400 300 ',"workspace":{"id":-99,"name":"special:magic"}')" \
  "$(win 0xc4 60 60 400 300 ',"mapped":false')" \
  "$(win 0xc5 70 70 400 300 ',"floating":false')" \
  "$(win 0xc6 80 80 0 0)"
run_mode tiling
if [[ $(jq -c 'keys' "$geom_file") == '["0xa1"]' ]]; then
  ok "fullscreen, maximized, special-workspace, unmapped, tiled and zero-size windows are not saved"
else bad "fullscreen, maximized, special-workspace, unmapped, tiled and zero-size windows are not saved ($(cat "$geom_file" 2>&1))"; fi

# Minimized windows: a floating one keeps its geometry and is saved; one that was tiled before
# it was minimized is floated only while hidden (listed in minimized-tiled) and is not saved.
fresh floating
clients "$(win 0xa1 100 120 800 600)" \
  "$(win 0xd1 500 500 500 400 ',"tags":["demiarch-minimized"]')" \
  "$(win 0xd2 0 40 900 700 ',"tags":["demiarch-minimized"]')" \
  "$(win 0xd3 520 300 450 350 ',"tags":["demiarch-revealed"]')"
mkdir -p "$work/run/demiarch"
printf '0xd2\t1\n' > "$work/run/demiarch/minimized-tiled"
run_mode tiling
if [[ $(saved 0xd1) == '[500,500,500,400]' && $(saved 0xd3) == '[520,300,450,350]' && -z $(saved 0xd2) ]]; then
  ok "minimized floating windows are saved; minimized windows that were tiled are not"
else bad "minimized floating windows are saved; minimized windows that were tiled are not ($(cat "$geom_file" 2>&1))"; fi
if [[ $(jq -r '.[] | select(.address == "0xd1") | .floating' "$MOCK/clients.json") == true ]]; then
  ok "a minimized window stays floating in Tiling (#172)"
else bad "a minimized window stays floating in Tiling (#172)"; fi
run_mode floating
if [[ $(geom 0xd1) == '[500,500,500,400,true]' && $(geom 0xd3) == '[520,300,450,350,true]' ]]; then
  ok "minimized and revealed floating windows go back to their saved geometry"
else bad "minimized and revealed floating windows go back to their saved geometry ($(geom 0xd1) $(geom 0xd3))"; fi

# A fullscreen window on the way back is left alone.
fresh floating
clients "$(win 0xa1 100 120 800 600)" "$(win 0xa2 1000 300 700 500)"
run_mode tiling
jq 'map(if .address == "0xa2" then .fullscreen = 2 else . end)' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
: > "$MOCK/log"
run_mode floating
if ! grep -E 'window\.(resize|move)' "$MOCK/log" | grep -q 'address:0xa2' && [[ $(geom 0xa1) == '[100,120,800,600,true]' ]]; then
  ok "a fullscreen window is not moved or resized on the way back to Floating"
else bad "a fullscreen window is not moved or resized on the way back to Floating"; fi

# ── missing and corrupt snapshots ────────────────────────────────────────────────────────
fresh tiling
clients "$(win 0xa1 0 40 1920 992 ',"floating":false')"
run_mode floating
if [[ $(geom 0xa1) == '[365,169,1190,734,true]' && ! -e $geom_file ]]; then
  ok "with no snapshot, windows floated from Tiling get the default Floating placement"
else bad "with no snapshot, windows floated from Tiling get the default Floating placement ($(geom 0xa1))"; fi

for bad_json in 'not json' '[1,2]' '{"0xa1": {"x": "a", "y": 1, "w": 2, "h": 3}}' '{"0xa1": 5}'; do
  fresh tiling
  clients "$(win 0xa1 0 40 1920 992 ',"floating":false')"
  mkdir -p "$work/run/demiarch"
  printf '%s\n' "$bad_json" > "$geom_file"
  run_mode floating
  if [[ $(geom 0xa1) == '[365,169,1190,734,true]' && $(cat "$work/state/demiarch/desktop-mode") == floating ]]; then
    ok "a corrupt snapshot ($bad_json) is ignored"
  else bad "a corrupt snapshot ($bad_json) is ignored ($(geom 0xa1))"; fi
done

# Asking for the current mode again does not touch the snapshot or the windows.
fresh floating
clients "$(win 0xa1 100 120 800 600)"
run_mode tiling
run_mode tiling
run_mode floating
run_mode floating
if [[ $(geom 0xa1) == '[100,120,800,600,true]' ]]; then ok "repeating the current mode leaves the saved geometry alone"
else bad "repeating the current mode leaves the saved geometry alone ($(geom 0xa1))"; fi

# Without XDG_RUNTIME_DIR the snapshot goes to the state directory, like minimize.sh.
fresh floating
clients "$(win 0xa1 100 120 800 600)"
env -u XDG_RUNTIME_DIR PATH="$work/bin:$PATH" HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" \
  XDG_STATE_HOME="$work/state" DEMIARCH_ROOT="$repo" HYPRLAND_INSTANCE_SIGNATURE=test "$mode_tool" tiling >/dev/null 2>&1
if [[ -f $work/state/demiarch/runtime/floating-geometry.json ]]; then ok "without XDG_RUNTIME_DIR the snapshot is kept in the state directory"
else bad "without XDG_RUNTIME_DIR the snapshot is kept in the state directory"; fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
