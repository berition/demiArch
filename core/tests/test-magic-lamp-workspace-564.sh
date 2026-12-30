#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Magic-lamp restore of a window on another workspace (#564): minimize.sh must switch to the
# window's workspace before the restore funnel starts, so the funnel plays there and the bar
# sees the workspace change. Runs shared/hypr/minimize.sh against a mock hyprctl and a stub
# magic-lamp.py. No Hyprland, no Wayland.
#
#   core/tests/test-magic-lamp-workspace-564.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
min=$tests_directory/../desktops/shared/hypr/minimize.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok() { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failed=$(( failed + 1 )); }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/state"
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
# Windows in $MOCK/clients.json, active workspace in $MOCK/workspace. Dispatches are logged to
# $MOCK/log. Focusing a workspace switches to it; focusing a window switches to its workspace.
set -u
[[ ${1:-} == -j ]] && shift
case ${1:-} in
  clients) cat "$MOCK/clients.json" ;;
  monitors)
    printf '[{"id":0,"name":"MOCK-1","x":0,"y":0,"width":1920,"height":1080,"scale":1,"activeWorkspace":{"id":%s,"name":"%s"}}]\n' \
      "$(cat "$MOCK/workspace")" "$(cat "$MOCK/workspace")" ;;
  activeworkspace) printf '{"name":"%s","id":%s}\n' "$(cat "$MOCK/workspace")" "$(cat "$MOCK/workspace")" ;;
  activewindow)
    a=$(cat "$MOCK/active" 2>/dev/null)
    if [[ -n $a ]]; then jq --arg a "$a" '[.[] | select(.address == $a)][0] // {}' "$MOCK/clients.json"; else echo '{}'; fi ;;
  cursorpos) cat "$MOCK/cursor.json" ;;
  getoption) echo "no such option" ;;
  dispatch)
    shift; d=$*
    echo "dispatch $d" >> "$MOCK/log"
    w=$(sed -n 's/.*hl\.dsp\.focus({ workspace = "\([^"]*\)" }).*/\1/p' <<< "$d")
    [[ -n $w ]] && echo "$w" > "$MOCK/workspace"
    # Like a workspace change that warps (another monitor, warp_on_change_workspace).
    [[ -n $w ]] && echo '{"x":800,"y":600}' > "$MOCK/cursor.json"
    mc=$(sed -n 's/.*cursor\.move({ x = \(-*[0-9.]*\), y = \(-*[0-9.]*\).*/\1 \2/p' <<< "$d")
    [[ -n $mc ]] && { read -r cx cy <<< "$mc"; printf '{"x":%s,"y":%s}\n' "$cx" "$cy" > "$MOCK/cursor.json"; }
    a=$(sed -n 's/.*hl\.dsp\.focus({ window = "address:\(0x[0-9a-fA-F]*\)" }).*/\1/p' <<< "$d")
    if [[ -n $a ]]; then
      echo "$a" > "$MOCK/active"
      ws=$(jq -r --arg a "$a" '.[] | select(.address == $a) | .workspace.name' "$MOCK/clients.json")
      [[ $ws =~ ^[0-9]+$ ]] && echo "$ws" > "$MOCK/workspace"
    fi
    t=$(sed -n 's/.*window\.tag({ window = "address:\(0x[0-9a-fA-F]*\)", tag = "\([-+]\)\([^"]*\)".*/\1 \2 \3/p' <<< "$d")
    if [[ -n $t ]]; then
      read -r addr op tag <<< "$t"
      if [[ $op == + ]]; then
        jq --arg a "$addr" --arg t "$tag" 'map(if .address == $a then .tags = (((.tags // []) + [$t]) | unique) else . end)' \
          "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
      else
        jq --arg a "$addr" --arg t "$tag" 'map(if .address == $a then .tags = [(.tags // [])[] | select(. != $t)] else . end)' \
          "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
      fi
    fi
    mvw=$(sed -n 's/.*window\.move({ window = "address:\(0x[0-9a-fA-F]*\)", workspace = "\([^"]*\)".*/\1 \2/p' <<< "$d")
    if [[ -n $mvw ]]; then
      read -r addr ws <<< "$mvw"
      jq --arg a "$addr" --arg w "$ws" 'map(if .address == $a then .workspace = {id: ($w | tonumber? // -98), name: $w} else . end)' \
        "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
    fi ;;
esac
MOCK
chmod +x "$work/bin/hyprctl"

# Stub magic-lamp.py: logs each call with the workspace active at that moment.
cat > "$work/bin/lamp" <<'STUB'
#!/usr/bin/env bash
echo "lamp $* | workspace $(cat "$MOCK/workspace")" >> "$MOCK/log"
exit 0
STUB
chmod +x "$work/bin/lamp"

export PATH=$work/bin:$PATH HOME=$work/home XDG_CONFIG_HOME=$work/home/.config
export XDG_RUNTIME_DIR=$work/run XDG_STATE_HOME=$work/state MOCK=$work/mock
export DEMIARCH_MAGIC_LAMP=1 DEMIARCH_MAGIC_LAMP_BIN=$work/bin/lamp WAYLAND_DISPLAY=mock
min_lock=$work/run/demiarch/minimize.lock

setup() {
  rm -rf "$MOCK" "$work/run/demiarch"
  mkdir -p "$MOCK" "$work/run/demiarch"
  : > "$MOCK/log"
  echo "$1" > "$MOCK/workspace"
  echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
  echo 0xd > "$MOCK/active"
  cat > "$MOCK/clients.json" <<'JSON'
[
 {"address":"0xa","monitor":0,"workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":1,"at":[100,100],"size":[800,600]},
 {"address":"0xb","monitor":0,"workspace":{"id":1,"name":"1"},"tags":["demiarch-minimized"],"focusHistoryID":2,"at":[100,100],"size":[800,600]},
 {"address":"0xd","monitor":0,"workspace":{"id":2,"name":"2"},"tags":[],"focusHistoryID":0,"at":[100,100],"size":[800,600]}
]
JSON
}

line_of() { grep -n -m1 -- "$1" "$MOCK/log" | cut -d: -f1; }
tags() { jq -r --arg a "$1" '.[] | select(.address == $a) | (.tags // []) | join(" ")' "$MOCK/clients.json"; }
lock_free() { flock -n -E 75 "$min_lock" true; }

# 1. Minimized window on workspace 1, workspace 2 in view.
setup 2
"$min" restore 0xb
sw=$(line_of 'dispatch hl.dsp.focus({ workspace = "1" })')
anim=$(line_of 'lamp animate restore 0xb')
focus=$(line_of 'dispatch hl.dsp.focus({ window = "address:0xb" })')
if [[ -n $sw && -n $anim && $sw -lt $anim ]]; then
  ok "restore switches to the window's workspace before the restore funnel starts"
else bad "restore switches to the window's workspace before the restore funnel starts (log: $(tr '\n' ';' < "$MOCK/log"))"; fi
if grep -q '^lamp animate restore 0xb .*| workspace 1$' "$MOCK/log"; then
  ok "the restore funnel starts while the window's workspace is in view"
else bad "the restore funnel starts while the window's workspace is in view (log: $(tr '\n' ';' < "$MOCK/log"))"; fi
if [[ -z $(tags 0xb) && $(cat "$MOCK/active") == 0xb && $(cat "$MOCK/workspace") == 1 ]]; then
  ok "restore still un-minimizes and focuses the window on its workspace"
else bad "restore still un-minimizes and focuses the window on its workspace (tags $(tags 0xb), active $(cat "$MOCK/active"), ws $(cat "$MOCK/workspace"))"; fi
if [[ -n $focus && -n $anim && $anim -lt $focus ]]; then ok "the window is focused after the funnel"
else bad "the window is focused after the funnel"; fi
if lock_free; then ok "minimize.lock is free after the restore"
else bad "minimize.lock is free after the restore"; fi

# 2. Same workspace in view: no workspace switch.
setup 1
"$min" restore 0xb
if ! grep -q 'workspace = "' "$MOCK/log" && grep -q '^lamp animate restore 0xb' "$MOCK/log"; then
  ok "restore on the workspace in view does not switch workspaces"
else bad "restore on the workspace in view does not switch workspaces (log: $(tr '\n' ';' < "$MOCK/log"))"; fi

# 3. Legacy window on special:minimized: restore plays no funnel for it (it has no minimized
# tag), so the workspace switch stays with the final focus.
setup 2
jq 'map(if .address == "0xb" then .tags = [] | .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
printf '0xb\t1\n' > "$work/run/demiarch/minimized-origins"
"$min" restore 0xb
sw=$(line_of 'dispatch hl.dsp.focus({ workspace = "1" })')
anim=$(line_of 'lamp animate restore 0xb')
wsb=$(jq -r '.[] | select(.address == "0xb") | .workspace.name' "$MOCK/clients.json")
if [[ -z $anim && -z $sw && $wsb == 1 && $(cat "$MOCK/active") == 0xb ]]; then
  ok "legacy special:minimized restore plays no funnel and returns the window to its workspace"
else bad "legacy special:minimized restore plays no funnel and returns the window to its workspace (ws $wsb, log: $(tr '\n' ';' < "$MOCK/log"))"; fi

# 4. Magic lamp off: no early switch, the final focus still brings the workspace into view.
setup 2
DEMIARCH_MAGIC_LAMP=0 "$min" restore 0xb
if ! grep -q 'workspace = "' "$MOCK/log" && [[ -z $(tags 0xb) && $(cat "$MOCK/workspace") == 1 ]]; then
  ok "with magic lamp off, restore leaves the workspace switch to the final focus"
else bad "with magic lamp off, restore leaves the workspace switch to the final focus (log: $(tr '\n' ';' < "$MOCK/log"))"; fi

# 5. --keep-cursor: the early workspace switch may warp the pointer; it goes back, and the
# pointer position saved for the final focus is still read after the animation (#539).
cursor() { jq -r '"\(.x),\(.y)"' "$MOCK/cursor.json"; }
setup 2
"$min" --keep-cursor restore 0xb
if [[ $(cursor) == 40,50 ]] && grep -q 'cursor.move({ x = 40, y = 50' "$MOCK/log"; then
  ok "--keep-cursor puts the pointer back after the early workspace switch"
else bad "--keep-cursor puts the pointer back after the early workspace switch (cursor $(cursor), log: $(tr '\n' ';' < "$MOCK/log"))"; fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
