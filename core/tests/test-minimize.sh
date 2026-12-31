#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Minimized windows stay on their workspace (demiArch #19): runs shared/hypr/minimize.sh and
# shared/waybar/taskbar.sh against a mock hyprctl. No Hyprland, no Waybar.
#
#   core/tests/test-minimize.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
desktops=$repo/desktops
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok() { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failed=$(( failed + 1 )); }

mkdir -p "$work/bin" "$work/home/.config/hypr"
cp /dev/null "$work/bin/.keep" && rm "$work/bin/.keep"
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
# Mock hyprctl: windows in $MOCK/clients.json, focused window in $MOCK/active, active workspace
# in $MOCK/workspace, cursor in $MOCK/cursor.json; every dispatch is logged to $MOCK/log.
# Focusing a window warps the cursor to 800,600, like Hyprland with cursor.no_warps off.
set -u
if [[ ${1:-} == -j ]]; then shift; fi
case ${1:-} in
  clients) cat "$MOCK/clients.json" ;;
  getoption)
    if [[ -f $MOCK/options.json ]]; then
      jq -c --arg k "${2:-}" '.[$k] // empty' "$MOCK/options.json" | grep . || echo "no such option"
    else echo "no such option"; fi ;;
  monitors) [[ -f $MOCK/monitors.json ]] && cat "$MOCK/monitors.json" ;;
  activewindow)
    a=$(cat "$MOCK/active" 2>/dev/null)
    if [[ -n $a ]]; then jq --arg a "$a" '[.[] | select(.address == $a)][0] // {}' "$MOCK/clients.json"
    else echo '{}'; fi ;;
  activeworkspace) printf '{"name":"%s","id":%s}\n' "$(cat "$MOCK/workspace")" "$(cat "$MOCK/workspace")" ;;
  cursorpos)
    if [[ -f $MOCK/cursor.json ]]; then cat "$MOCK/cursor.json"
    else echo '{"x":40,"y":50}'; fi
    echo "cursorpos $(jq -r '"\(.x),\(.y)"' "$MOCK/cursor.json" 2>/dev/null)" >> "$MOCK/log" ;;
  dispatch)
    shift; d=$*
    echo "$d" >> "$MOCK/log"
    python3 - "$MOCK" "$d" <<'PY'
import json, re, sys
m, d = sys.argv[1], sys.argv[2]
path = m + "/clients.json"
cl = json.load(open(path))
def find(a):
    return next((c for c in cl if c["address"] == a), None)
t = re.search(r'window\.tag\(\{ window = "address:(0x[0-9a-fA-F]+)", tag = "([-+])([^"]+)"', d)
if t:
    c = find(t.group(1))
    if c is not None:
        tags = c.setdefault("tags", [])
        if t.group(2) == "+":
            if t.group(3) not in tags: tags.append(t.group(3))
        elif t.group(3) in tags:
            tags.remove(t.group(3))
mv = re.search(r'window\.move\(\{ window = "address:(0x[0-9a-fA-F]+)", workspace = "([^"]+)"', d)
if mv:
    c = find(mv.group(1))
    if c is not None:
        ws = mv.group(2)
        c["workspace"] = {"name": ws, "id": int(ws) if ws.isdigit() else -98}
fs = re.search(r'window\.fullscreen\(\{ window = "address:(0x[0-9a-fA-F]+)", mode = "(maximized|fullscreen)", action = "(set|unset)"',
              d)
if fs:
    c = find(fs.group(1))
    if c is not None:
        want = 1 if fs.group(2) == "maximized" else 2
        if fs.group(3) == "set":
            c["fullscreen"] = want
        elif c.get("fullscreen", 0) == want:
            c["fullscreen"] = 0
f = re.search(r'(?<!window\.)focus\(\{ window = "address:(0x[0-9a-fA-F]+)"', d)
if f:
    open(m + "/active", "w").write(f.group(1))
    tgt = find(f.group(1))
    if tgt is not None:
        order = sorted(cl, key=lambda c: c.get("focusHistoryID", 0))
        order.remove(tgt); order.insert(0, tgt)
        for i, c in enumerate(order): c["focusHistoryID"] = i
    json.dump({"x": 800, "y": 600}, open(m + "/cursor.json", "w"))
mvcur = re.search(r'cursor\.move\(\{ x = (-?[0-9.]+), y = (-?[0-9.]+)', d)
if mvcur:
    def num(s):
        v = float(s)
        return int(v) if v.is_integer() else v
    json.dump({"x": num(mvcur.group(1)), "y": num(mvcur.group(2))}, open(m + "/cursor.json", "w"))
json.dump(cl, open(path, "w"))
PY
    ;;
esac
MOCK
chmod +x "$work/bin/hyprctl"
ln -s "$desktops/shared/hypr/minimize.sh" "$work/home/.config/hypr/minimize.sh"

export PATH=$work/bin:$PATH HOME=$work/home XDG_CONFIG_HOME=$work/home/.config
export MOCK=$work/mock

# setup MODE RUNTIME(1 = use XDG_RUNTIME_DIR): fresh state directories.
setup() {
  rm -rf "$MOCK" "$work/run" "$work/state"
  mkdir -p "$MOCK" "$work/run" "$work/state/demiarch" "$work/home/.config/hypr"
  echo "$1" > "$work/state/demiarch/desktop-mode"
  export XDG_STATE_HOME=$work/state
  if [[ ${2:-1} == 1 ]]; then export XDG_RUNTIME_DIR=$work/run; run_dir=$work/run/demiarch
  else unset XDG_RUNTIME_DIR; run_dir=$work/state/demiarch/runtime; fi
  echo 1 > "$MOCK/workspace"
  echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
  : > "$MOCK/log"
}

# Windows: 0xa focused on 1; 0xb (history 2) and 0xc (history 1) also on 1; 0xd on 2.
windows() {
  cat > "$MOCK/clients.json" <<'JSON'
[
 {"address":"0xa","workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":0},
 {"address":"0xb","workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":2},
 {"address":"0xc","workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":1},
 {"address":"0xd","workspace":{"id":2,"name":"2"},"tags":[],"focusHistoryID":3}
]
JSON
  echo 0xa > "$MOCK/active"
}

min=${desktops}/shared/hypr/minimize.sh
tb=${desktops}/shared/waybar/taskbar.sh

tags() { jq -r --arg a "$1" '.[] | select(.address == $a) | (.tags // []) | join(" ")' "$MOCK/clients.json"; }
ws() { jq -r --arg a "$1" '.[] | select(.address == $a) | .workspace.name' "$MOCK/clients.json"; }
active() { cat "$MOCK/active"; }
cursor() { jq -r '"\(.x),\(.y)"' "$MOCK/cursor.json"; }
origins() { cat "$run_dir/minimized-origins" 2>/dev/null; }
fsstate() { cat "$run_dir/minimized-fullscreen" 2>/dev/null; }
fs() { jq -r --arg a "$1" '.[] | select(.address == $a) | .fullscreen // 0' "$MOCK/clients.json"; }
# setfs ADDRESS MODE: make a window maximized (1) or fullscreen (2).
setfs() { jq --arg a "$1" --argjson m "$2" 'map(if .address == $a then .fullscreen = $m else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"; }

# ── minimize ─────────────────────────────────────────────────────────────────────────────
setup standard; windows
"$min" minimize
if [[ $(tags 0xa) == demiarch-minimized && $(ws 0xa) == 1 ]]; then ok "minimize tags the focused window and leaves it on its workspace"
else bad "minimize tags the focused window and leaves it on its workspace ($(tags 0xa) on $(ws 0xa))"; fi
if grep -q $'0xa\t1' <<< "$(origins)"; then ok "minimize records the originating workspace"
else bad "minimize records the originating workspace ($(origins))"; fi
if [[ $(active) == 0xc ]]; then ok "minimize moves focus to the most recently used other window on the workspace"
else bad "minimize moves focus to the most recently used other window on the workspace (active $(active))"; fi
if grep -q 'special' "$MOCK/log"; then bad "minimize never moves a window to special:minimized"
else ok "minimize never moves a window to special:minimized"; fi

# The next minimize skips windows that are already minimized.
"$min" minimize
if [[ $(tags 0xc) == demiarch-minimized && $(active) == 0xb ]]; then ok "a second minimize hands focus to the remaining window"
else bad "a second minimize hands focus to the remaining window (0xc: $(tags 0xc), active $(active))"; fi

# Minimizing a window that is not focused leaves the focus alone.
setup standard; windows
"$min" minimize 0xb
if [[ $(tags 0xb) == demiarch-minimized && $(active) == 0xa ]]; then ok "minimizing an unfocused window keeps the focus"
else bad "minimizing an unfocused window keeps the focus (active $(active))"; fi

# No other window on the workspace: nothing to focus.
setup standard
echo '[{"address":"0xa","workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":0}]' > "$MOCK/clients.json"
echo 0xa > "$MOCK/active"
"$min" minimize
if [[ $(tags 0xa) == demiarch-minimized ]] && ! grep -q 'focus' "$MOCK/log"; then ok "minimizing the only window does not focus anything else"
else bad "minimizing the only window does not focus anything else"; fi

# Tiling mode minimizes just like Floating mode (#172), floating a tiled window while hidden
# and restoring its tiled state when un-minimized.
setup tiling; windows
jq 'map(if .address == "0xa" then .floating = false else . end)' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" minimize
if [[ $(tags 0xa) == demiarch-minimized ]] && grep -q 'window.float.*action = "set"' "$MOCK/log"; then
  ok "minimize works in Tiling mode and floats tiled windows while hidden (#172)"
else bad "minimize works in Tiling mode and floats tiled windows while hidden (#172)"; fi
"$min" restore 0xa
if [[ -z $(tags 0xa) ]] && grep -q 'window.float.*action = "unset"' "$MOCK/log"; then
  ok "restore in Tiling mode puts a previously tiled window back into tiles (#172)"
else bad "restore in Tiling mode puts a previously tiled window back into tiles (#172)"; fi

# ── restore ──────────────────────────────────────────────────────────────────────────────
setup standard; windows
"$min" minimize 0xb
echo 0xd > "$MOCK/active"; echo 2 > "$MOCK/workspace"
"$min" restore 0xb
if [[ -z $(tags 0xb) && $(ws 0xb) == 1 && $(active) == 0xb ]]; then ok "restore removes the tag and focuses the window on its workspace"
else bad "restore removes the tag and focuses the window on its workspace"; fi
if [[ -z $(origins) ]]; then ok "restore forgets the originating workspace"
else bad "restore forgets the originating workspace ($(origins))"; fi

# Legacy: a window on special:minimized goes back to where it was minimized from.
setup standard; windows
"$min" minimize 0xb
jq 'map(if .address == "0xb" then .tags = [] | .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" restore 0xb
if [[ $(ws 0xb) == 1 && -z $(tags 0xb) && $(active) == 0xb ]]; then ok "restore brings a legacy special:minimized window back to its workspace"
else bad "restore brings a legacy special:minimized window back to its workspace ($(ws 0xb))"; fi

# ── toggle ───────────────────────────────────────────────────────────────────────────────
setup standard; windows
"$min" toggle 0xb
t1=$(tags 0xb)
"$min" toggle 0xb
if [[ $t1 == demiarch-minimized && -z $(tags 0xb) && $(active) == 0xb ]]; then ok "toggle minimizes, then restores"
else bad "toggle minimizes, then restores ($t1 / $(tags 0xb))"; fi

# ── show-desktop ───────────────────────────────────────────────────────────────
setup standard; windows
"$min" minimize 0xb
"$min" minimize 0xd
"$min" show-desktop
if [[ $(tags 0xb) == demiarch-revealed && $(tags 0xd) == demiarch-revealed && -e $run_dir/minimized-revealed ]]; then
  ok "show-desktop reveals minimized windows in place"
else bad "show-desktop reveals minimized windows in place ($(tags 0xb) / $(tags 0xd))"; fi
"$min" minimize 0xc
if [[ $(tags 0xc) == demiarch-revealed ]]; then ok "a window minimized while revealed is revealed too"
else bad "a window minimized while revealed is revealed too ($(tags 0xc))"; fi
"$min" show-desktop
if [[ $(tags 0xb) == demiarch-minimized && $(tags 0xc) == demiarch-minimized && $(tags 0xd) == demiarch-minimized &&
      ! -e $run_dir/minimized-revealed && $(ws 0xb) == 1 ]]; then ok "show-desktop again hides the revealed windows"
else bad "show-desktop again hides the revealed windows ($(tags 0xb) / $(tags 0xc) / $(tags 0xd))"; fi

# ── adopt ────────────────────────────────────────────────────────────────────────────────
setup standard; windows
jq 'map(if .address == "0xd" then .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" adopt
if [[ $(ws 0xd) == 1 && $(tags 0xd) == demiarch-minimized ]] && grep -q $'0xd\t1' <<< "$(origins)"; then
  ok "adopt moves legacy special:minimized windows to the workspace in view, minimized"
else bad "adopt moves legacy special:minimized windows to the workspace in view, minimized ($(ws 0xd), $(tags 0xd))"; fi

setup standard; windows
touch "$work/run/demiarch/minimized-revealed" 2>/dev/null || { mkdir -p "$work/run/demiarch"; touch "$work/run/demiarch/minimized-revealed"; }
jq 'map(if .address == "0xd" then .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" adopt
if [[ $(ws 0xd) == 1 && $(tags 0xd) == demiarch-revealed ]]; then ok "adopt uses demiarch-revealed while show-desktop is showing minimized windows"
else bad "adopt uses demiarch-revealed while show-desktop is showing minimized windows ($(tags 0xd))"; fi

# ── taskbar clicks ───────────────────────────────────────────────────────────────────────
setup standard; windows
"$min" minimize 0xb
: > "$MOCK/log"
"$tb" 0xb 1
if [[ -z $(tags 0xb) && $(active) == 0xb ]]; then ok "taskbar: clicking a minimized window restores it"
else bad "taskbar: clicking a minimized window restores it ($(tags 0xb), active $(active))"; fi

"$tb" 0xc 1
if [[ $(active) == 0xc && -z $(tags 0xc) ]]; then ok "taskbar: clicking an unfocused window focuses it"
else bad "taskbar: clicking an unfocused window focuses it (active $(active))"; fi

# Button 1 on an unfocused window focuses it and then raises it to the top (#702).
raise_after_focus() {
  local addr=$1 label=$2
  : > "$MOCK/log"
  "$tb" "$addr" 1
  local f r
  f=$(grep -nF "hl.dsp.focus({ window = \"address:$addr\" })" "$MOCK/log" | head -1 | cut -d: -f1)
  r=$(grep -nF "hl.dsp.window.alter_zorder({ mode = \"top\", window = \"address:$addr\" })" "$MOCK/log" | head -1 | cut -d: -f1)
  if [[ -n $f && -n $r && $f -lt $r && $(active) == "$addr" ]]; then ok "$label"
  else bad "$label (focus line ${f:-none}, raise line ${r:-none}, active $(active)): $(tr '\n' ';' < "$MOCK/log")"; fi
}
setup standard; windows
raise_after_focus 0xc "taskbar: left-click on an unfocused floating window focuses it, then raises it (#702)"
setup tiling; windows
raise_after_focus 0xb "taskbar: left-click on an unfocused tiled window focuses it, then raises it (#702)"
setup standard; windows
raise_after_focus 0xd "taskbar: left-click on a window on another workspace focuses it, then raises it (#702)"

# The toggle and restore paths keep their behaviour and do not raise.
no_raise() {
  ! grep -q 'alter_zorder' "$MOCK/log"
}
setup standard; windows
"$tb" 0xc 1
: > "$MOCK/log"
"$tb" 0xc 1
if [[ $(tags 0xc) == demiarch-minimized && $(ws 0xc) == 1 ]] && no_raise; then
  ok "taskbar: clicking the focused window still minimizes it without raising (#702)"
else bad "taskbar: clicking the focused window still minimizes it without raising (#702) ($(tags 0xc), $(tr '\n' ';' < "$MOCK/log"))"; fi
: > "$MOCK/log"
"$tb" 0xc 1
if [[ -z $(tags 0xc) && $(active) == 0xc ]] && no_raise; then
  ok "taskbar: clicking a minimized window still restores it without an extra raise (#702)"
else bad "taskbar: clicking a minimized window still restores it without an extra raise (#702) ($(tags 0xc), $(tr '\n' ';' < "$MOCK/log"))"; fi
setup standard; windows
: > "$MOCK/log"
"$tb" 0xb 3
if [[ $(tags 0xb) == demiarch-minimized ]] && no_raise; then ok "taskbar: right-click minimize does not raise (#702)"
else bad "taskbar: right-click minimize does not raise (#702) ($(tags 0xb))"; fi

setup standard; windows
"$tb" 0xc 1
"$tb" 0xc 1
if [[ $(tags 0xc) == demiarch-minimized && $(ws 0xc) == 1 ]]; then ok "taskbar: clicking the focused window minimizes it"
else bad "taskbar: clicking the focused window minimizes it ($(tags 0xc))"; fi

setup standard; windows
"$min" show-desktop
"$min" minimize 0xb
"$tb" 0xb 1
if [[ -z $(tags 0xb) && $(active) == 0xb ]]; then ok "taskbar: clicking a revealed minimized window restores it"
else bad "taskbar: clicking a revealed minimized window restores it ($(tags 0xb))"; fi

setup standard; windows
jq 'map(if .address == "0xb" then .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$tb" 0xb 1
if [[ $(ws 0xb) == 1 && $(active) == 0xb ]]; then ok "taskbar: clicking a legacy special:minimized window restores it"
else bad "taskbar: clicking a legacy special:minimized window restores it ($(ws 0xb))"; fi

setup standard; windows
"$tb" 0xb 3
t1=$(tags 0xb)
"$tb" 0xb 3
if [[ $t1 == demiarch-minimized && -z $(tags 0xb) ]]; then ok "taskbar: right-click minimizes, then restores"
else bad "taskbar: right-click minimizes, then restores ($t1 / $(tags 0xb))"; fi
"$tb" 0xd 2
if grep -q 'window.close({ window = "address:0xd" })' "$MOCK/log"; then ok "taskbar: middle-click closes the window"
else bad "taskbar: middle-click closes the window"; fi

setup tiling; windows
"$tb" 0xa 1
"$tb" 0xb 3
if [[ $(tags 0xa) == demiarch-minimized && $(tags 0xb) == demiarch-minimized ]]; then
  ok "taskbar: Tiling mode minimizes on active left-click and right-click, same as Floating (#172)"
else bad "taskbar: Tiling mode minimizes on active left-click and right-click, same as Floating (#172) (0xa=$(tags 0xa) 0xb=$(tags 0xb))"; fi

# Taskbar clicks must not warp the cursor (#168). Hyprland's focus dispatcher warps unless
# cursor.no_warps is set; Super+H/J/K/L still rely on that warp, so the taskbar puts the
# pointer back after focusing.
for mode in standard tiling; do
  setup "$mode"; windows
  "$tb" 0xc 1
  if [[ $(active) == 0xc && $(cursor) == 40,50 ]]; then
    ok "taskbar: clicking a window in $mode focuses it and leaves the cursor"
  else bad "taskbar: clicking a window in $mode focuses it and leaves the cursor (active $(active), cursor $(cursor))"; fi
done

setup standard; windows
"$min" minimize 0xb
echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
"$tb" 0xb 1
if [[ -z $(tags 0xb) && $(active) == 0xb && $(cursor) == 40,50 ]]; then
  ok "taskbar: restoring a minimized window leaves the cursor"
else bad "taskbar: restoring a minimized window leaves the cursor (cursor $(cursor))"; fi

setup tiling; windows
"$tb" 0xb 3
if [[ $(tags 0xb) == demiarch-minimized && $(cursor) == 40,50 ]]; then
  ok "taskbar: right-click minimize in Tiling leaves the cursor"
else bad "taskbar: right-click minimize in Tiling leaves the cursor (tags $(tags 0xb), cursor $(cursor))"; fi

# ── state directories ────────────────────────────────────────────────────────────────────
setup standard 0; windows
"$min" minimize 0xb
if [[ -f $work/state/demiarch/runtime/minimized-origins ]] && grep -q $'0xb\t1' <<< "$(origins)"; then
  ok "without XDG_RUNTIME_DIR the state goes under XDG_STATE_HOME"
else bad "without XDG_RUNTIME_DIR the state goes under XDG_STATE_HOME"; fi
setup standard 1; windows
"$min" minimize 0xb
if [[ -f $work/run/demiarch/minimized-origins && ! -e $work/state/demiarch/runtime ]]; then
  ok "with XDG_RUNTIME_DIR the state goes there"
else bad "with XDG_RUNTIME_DIR the state goes there"; fi

# Closed windows are dropped from the remembered workspaces.
jq 'map(select(.address != "0xb"))' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" minimize 0xc
if ! grep -q 0xb <<< "$(origins)" && grep -q 0xc <<< "$(origins)"; then ok "closed windows are pruned from the remembered workspaces"
else bad "closed windows are pruned from the remembered workspaces ($(origins))"; fi

if "$min" restore nonsense >/dev/null 2>&1; then bad "a bad address is rejected"; else ok "a bad address is rejected"; fi


# ── maximized / fullscreen windows ───────────────────────────────────────────────────────
# Hyprland 0.57.2 hit-tests a workspace's maximized or fullscreen window before no_focus, so a
# minimized one must leave that state (and get it back when restored).
for mode in 1 2; do
  if [[ $mode == 1 ]]; then name=maximized; else name=fullscreen; fi
  setup standard; windows
  setfs 0xb "$mode"
  "$min" minimize 0xb
  if [[ $(tags 0xb) == demiarch-minimized && $(fs 0xb) == 0 ]] && grep -q "$(printf '0xb\t%s' "$mode")" <<< "$(fsstate)"; then
    ok "minimizing a $name window takes it out of $name and saves that state"
  else bad "minimizing a $name window takes it out of $name and saves that state (fs $(fs 0xb), saved $(fsstate))"; fi
  if grep -q "window.fullscreen({ window = \"address:0xb\", mode = \"$name\", action = \"unset\" })" "$MOCK/log"; then
    ok "the $name window is unset by address"
  else bad "the $name window is unset by address"; fi

  # show-desktop shows it as it was, and hides it out of that state again.
  "$min" show-desktop
  r1=$(fs 0xb)
  "$min" show-desktop
  if [[ $r1 == "$mode" && $(fs 0xb) == 0 && $(tags 0xb) == demiarch-minimized ]] && grep -q 0xb <<< "$(fsstate)"; then
    ok "show-desktop shows a minimized $name window $name, and hides it out of $name again"
  else bad "show-desktop shows a minimized $name window $name, and hides it out of $name again ($r1 / $(fs 0xb))"; fi

  "$min" restore 0xb
  if [[ -z $(tags 0xb) && $(fs 0xb) == "$mode" && $(active) == 0xb && -z $(fsstate) ]]; then
    ok "restoring a $name window makes it $name again and forgets the saved state"
  else bad "restoring a $name window makes it $name again and forgets the saved state (fs $(fs 0xb), saved $(fsstate))"; fi
done

# A window minimized while show-desktop shows the minimized windows stays as it is until hidden.
setup standard; windows
setfs 0xb 1
"$min" show-desktop
"$min" minimize 0xb
m1=$(fs 0xb)
"$min" show-desktop
if [[ $m1 == 1 && $(fs 0xb) == 0 && $(tags 0xb) == demiarch-minimized ]]; then
  ok "a maximized window minimized while revealed stays maximized until show-desktop hides it"
else bad "a maximized window minimized while revealed stays maximized until show-desktop hides it ($m1 / $(fs 0xb))"; fi

# Plain windows never get a fullscreen dispatch.
setup standard; windows
"$min" minimize 0xb
"$min" restore 0xb
if ! grep -q fullscreen "$MOCK/log" && [[ -z $(fsstate) ]]; then ok "minimizing a normal window does not touch fullscreen"
else bad "minimizing a normal window does not touch fullscreen"; fi

# Changing maximized/fullscreen state while revealed updates the saved state on re-hide.
setup standard; windows
"$min" minimize 0xb
"$min" show-desktop
setfs 0xb 1
"$min" show-desktop
if [[ $(fs 0xb) == 0 && $(tags 0xb) == demiarch-minimized ]] && grep -q $'0xb\t1' <<< "$(fsstate)"; then
  ok "show-desktop re-hide unsets and saves a window maximized while revealed"
else bad "show-desktop re-hide unsets and saves a window maximized while revealed (fs $(fs 0xb), saved $(fsstate))"; fi
"$min" show-desktop
setfs 0xb 2
"$min" show-desktop
if [[ $(fs 0xb) == 0 && $(tags 0xb) == demiarch-minimized ]] && grep -q $'0xb\t2' <<< "$(fsstate)"; then
  ok "show-desktop re-hide updates saved state when switched from maximized to fullscreen while revealed"
else bad "show-desktop re-hide updates saved state when switched from maximized to fullscreen while revealed (fs $(fs 0xb), saved $(fsstate))"; fi
"$min" restore 0xb
if [[ $(fs 0xb) == 2 && -z $(fsstate) ]]; then ok "restoring applies the fullscreen state set while revealed"
else bad "restoring applies the fullscreen state set while revealed (fs $(fs 0xb), saved $(fsstate))"; fi

# Un-maximizing while revealed drops the saved state so restore does not re-maximize.
setup standard; windows
setfs 0xb 1
"$min" minimize 0xb
"$min" show-desktop
setfs 0xb 0
"$min" show-desktop
if [[ $(fs 0xb) == 0 && -z $(fsstate) ]]; then
  "$min" restore 0xb
  if [[ $(fs 0xb) == 0 ]]; then ok "un-maximizing while revealed drops saved state and restore keeps it un-maximized"
  else bad "un-maximizing while revealed drops saved state and restore keeps it un-maximized (fs $(fs 0xb))"; fi
else bad "un-maximizing while revealed drops saved state and restore keeps it un-maximized (saved $(fsstate))"; fi

# Stale saved fullscreen state on a reused address is cleared when minimizing a normal window.
setup standard; windows
mkdir -p "$run_dir"
printf '0xb\t1\n' > "$run_dir/minimized-fullscreen"
"$min" minimize 0xb
"$min" restore 0xb
if [[ $(fs 0xb) == 0 && -z $(fsstate) ]]; then ok "minimizing a normal window clears any stale saved fullscreen state"
else bad "minimizing a normal window clears any stale saved fullscreen state (fs $(fs 0xb), saved $(fsstate))"; fi

# ── clear-all (switching to Tiling mode) ─────────────────────────────────────────────────
setup standard; windows
setfs 0xb 1
"$min" minimize 0xb
"$min" minimize 0xc
"$min" clear-all
if [[ -z $(tags 0xb) && -z $(tags 0xc) && $(fs 0xb) == 1 && -z $(origins) && -z $(fsstate) ]]; then
  ok "clear-all un-minimizes every window, gives maximized ones their state back and clears the state"
else bad "clear-all un-minimizes every window, gives maximized ones their state back and clears the state (0xb: $(tags 0xb) fs $(fs 0xb), 0xc: $(tags 0xc))"; fi

setup standard; windows
"$min" minimize 0xb
"$min" show-desktop
"$min" clear-all
if [[ -z $(tags 0xb) && ! -e $run_dir/minimized-revealed ]]; then ok "clear-all also clears revealed windows and the show-desktop flag"
else bad "clear-all also clears revealed windows and the show-desktop flag ($(tags 0xb))"; fi

# Legacy window on special:minimized goes back to its workspace.
setup standard; windows
"$min" minimize 0xd
jq 'map(if .address == "0xd" then .tags = [] | .workspace = {id: -98, name: "special:minimized"} else . end)' \
  "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
"$min" clear-all
if [[ $(ws 0xd) == 2 ]]; then ok "clear-all brings a legacy special:minimized window back to its workspace"
else bad "clear-all brings a legacy special:minimized window back to its workspace ($(ws 0xd))"; fi

# core/tools/mode calls clear-all when switching to Tiling, not when switching to Floating.
mode_tool=$repo/tools/mode
if [[ -f $mode_tool ]]; then
  setup standard; windows
  "$min" minimize 0xb
  mkdir -p "$work/modehome/.config/hypr" "$work/modebin"
  ln -sfn "$min" "$work/modehome/.config/hypr/minimize.sh"
  ln -sfn "$work/bin/hyprctl" "$work/modebin/hyprctl"
  runmode() { env PATH="$work/modebin:$PATH" HOME="$work/modehome" XDG_CONFIG_HOME="$work/modehome/.config" \
    XDG_STATE_HOME="$work/state" XDG_RUNTIME_DIR="$work/run" DEMIARCH_ROOT="$repo" \
    HYPRLAND_INSTANCE_SIGNATURE=test "$mode_tool" "$@" >/dev/null 2>&1; }
  runmode standard
  if [[ $(tags 0xb) == demiarch-minimized ]]; then ok "demiarch mode standard leaves minimized windows minimized"
  else bad "demiarch mode standard leaves minimized windows minimized ($(tags 0xb))"; fi
  runmode tiling
  if [[ $(tags 0xb) == demiarch-minimized ]]; then ok "demiarch mode tiling keeps minimized windows minimized (#172)"
  else bad "demiarch mode tiling keeps minimized windows minimized (#172) ($(tags 0xb))"; fi
fi

# ── magic-lamp lock and diagnostics (#279 follow-up) ──────────────────────────────────────
setup standard; windows
jq 'map(. + {at: [100, 100], size: [800, 600]})' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
cat > "$work/bin/slow-lamp" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$MOCK/lamp.log"
if [[ ${1:-} == animate ]]; then
  echo "stub overlay problem" >&2
  sleep 4
fi
STUB
chmod +x "$work/bin/slow-lamp"
export DEMIARCH_MAGIC_LAMP_BIN=$work/bin/slow-lamp

# Enabled by default again after v0.1.24 (#315): minimize and restore start magic-lamp.py.
"$min" minimize 0xa
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q '^animate minimize 0xa' "$MOCK/lamp.log" 2>/dev/null && break; sleep 0.1; done
if [[ $(tags 0xa) == demiarch-minimized ]] && grep -q '^capture 0xa' "$MOCK/lamp.log" 2>/dev/null \
  && grep -q '^animate minimize 0xa' "$MOCK/lamp.log" 2>/dev/null; then
  ok "default minimize spawns magic-lamp.py"
else
  bad "default minimize spawns magic-lamp.py (tags: $(tags 0xa), lamp: $(cat "$MOCK/lamp.log" 2>/dev/null))"
fi
sleep 4
: > "$MOCK/lamp.log"
"$min" restore 0xa
if [[ -z $(tags 0xa) ]] && grep -q '^animate restore 0xa' "$MOCK/lamp.log" 2>/dev/null; then
  ok "default restore spawns magic-lamp.py"
else
  bad "default restore spawns magic-lamp.py (tags: $(tags 0xa), lamp: $(cat "$MOCK/lamp.log" 2>/dev/null))"
fi
sleep 4
: > "$MOCK/lamp.log"
mkdir -p "$work/home/.config/demiarch"
echo '{"enabled": false}' > "$work/home/.config/demiarch/magic-lamp.json"
"$min" minimize 0xa
"$min" restore 0xa
sleep 0.3
if [[ -z $(tags 0xa) && ! -s $MOCK/lamp.log ]]; then
  ok '"enabled": false in magic-lamp.json keeps magic-lamp.py from being spawned'
else
  bad '"enabled": false in magic-lamp.json keeps magic-lamp.py from being spawned'
fi
rm -f "$work/home/.config/demiarch/magic-lamp.json"

# Opt in through "enabled": true in magic-lamp.json.
echo '{"enabled": true}' > "$work/home/.config/demiarch/magic-lamp.json"
"$min" minimize 0xa
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q '^capture 0xa' "$MOCK/lamp.log" 2>/dev/null && break; sleep 0.1; done
if grep -q '^capture 0xa' "$MOCK/lamp.log" 2>/dev/null; then
  ok '"enabled": true in magic-lamp.json opts in to magic-lamp.py'
else
  bad '"enabled": true in magic-lamp.json opts in to magic-lamp.py'
fi
sleep 4
"$min" restore 0xa
sleep 4
rm -f "$work/home/.config/demiarch/magic-lamp.json"
: > "$MOCK/lamp.log"

# Opt in through DEMIARCH_MAGIC_LAMP=1 for the lock and diagnostics checks below.
export DEMIARCH_MAGIC_LAMP=1
"$min" minimize 0xa
if [[ $(tags 0xa) == demiarch-minimized ]]; then :; else bad "minimize with a slow magic-lamp stub still minimizes"; fi
sleep 0.3
if flock -n -E 75 "$run_dir/minimize.lock" true; then
  ok "backgrounded magic-lamp.py does not hold minimize.lock (fd 9 closed)"
else
  bad "backgrounded magic-lamp.py does not hold minimize.lock (fd 9 closed)"
fi
started=$(date +%s.%N)
"$min" restore 0xa
ended=$(date +%s.%N)
if [[ -z $(tags 0xa) ]] && awk -v s="$started" -v e="$ended" 'BEGIN { exit !(e - s < 3.5) }'; then
  ok "restore right after minimize is not blocked by the backgrounded minimize animation"
else
  bad "restore right after minimize is not blocked by the backgrounded minimize animation (tags: $(tags 0xa))"
fi
lamp_log=$run_dir/magic-lamp/magic-lamp.log
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q 'stub overlay problem' "$lamp_log" 2>/dev/null && break; sleep 0.2; done
if grep -q 'stub overlay problem' "$lamp_log" 2>/dev/null; then
  ok "magic-lamp.py stderr is kept in magic-lamp.log"
else
  bad "magic-lamp.py stderr is kept in magic-lamp.log"
fi
sleep 4

# ── grok-bot client minimizes and restores through minimize.sh ────────────────────────────
setup standard
export DEMIARCH_MAGIC_LAMP_DISABLE=1
cat > "$MOCK/clients.json" <<'JSON'
[
 {"address":"0xe","class":"grok-bot","title":"Grok Bot","workspace":{"id":1,"name":"1"},"tags":[],"pinned":false,"fullscreen":0,"floating":true,"at":[200,120],"size":[1200,800],"focusHistoryID":0},
 {"address":"0xb","class":"foot","workspace":{"id":1,"name":"1"},"tags":[],"pinned":false,"fullscreen":0,"focusHistoryID":1}
]
JSON
echo 0xe > "$MOCK/active"
"$min" minimize
if [[ $(tags 0xe) == demiarch-minimized && $(ws 0xe) == 1 && $(active) == 0xb ]]; then
  ok "grok-bot client minimizes through minimize.sh and hands focus to the other window"
else
  bad "grok-bot client minimizes through minimize.sh and hands focus to the other window (tags: $(tags 0xe), active $(active))"
fi
"$min" toggle 0xe
if [[ -z $(tags 0xe) && $(active) == 0xe ]]; then
  ok "grok-bot client restores through minimize.sh toggle (taskbar pill click)"
else
  bad "grok-bot client restores through minimize.sh toggle (taskbar pill click) (tags: $(tags 0xe), active $(active))"
fi
"$min" toggle
if [[ $(tags 0xe) == demiarch-minimized ]]; then
  "$min" restore 0xe
  if [[ -z $(tags 0xe) && $(active) == 0xe && $(fs 0xe) == 0 ]]; then
    ok "grok-bot client minimizes with minimize.sh toggle and restores cleanly"
  else
    bad "grok-bot client minimizes with minimize.sh toggle and restores cleanly (tags: $(tags 0xe))"
  fi
else
  bad "grok-bot client minimizes with minimize.sh toggle and restores cleanly (toggle did not minimize)"
fi
unset DEMIARCH_MAGIC_LAMP_BIN DEMIARCH_MAGIC_LAMP_DISABLE DEMIARCH_MAGIC_LAMP

# ── no geometry flash (#481) ─────────────────────────────────────────────────────────────
# line_of PATTERN: line number of the first dispatch in $MOCK/log matching PATTERN (0 if none).
line_of() { local n; n=$(grep -n -m1 -F -- "$1" "$MOCK/log" | cut -d: -f1); echo "${n:-0}"; }
# before FIRST SECOND: both dispatches happened, FIRST before SECOND.
before() { local x y; x=$(line_of "$1"); y=$(line_of "$2"); (( x > 0 && y > 0 && x < y )); }

for mode in 1 2; do
  if [[ $mode == 1 ]]; then name=maximized; else name=fullscreen; fi
  setup tiling; windows
  export DEMIARCH_MAGIC_LAMP_DISABLE=1
  setfs 0xa "$mode"
  "$min" minimize 0xa
  hide='window.tag({ window = "address:0xa", tag = "+demiarch-minimized" })'
  if before "$hide" "window.fullscreen({ window = \"address:0xa\", mode = \"$name\", action = \"unset\" })" \
    && before "$hide" 'window.float({ window = "address:0xa", action = "set" })'; then
    ok "minimizing a tiled $name window hides it before changing its geometry (#481)"
  else bad "minimizing a tiled $name window hides it before changing its geometry (#481) ($(cat "$MOCK/log"))"; fi

  : > "$MOCK/log"
  "$min" restore 0xa
  show='window.tag({ window = "address:0xa", tag = "-demiarch-minimized" })'
  if before 'window.float({ window = "address:0xa", action = "unset" })' "$show" \
    && before "window.fullscreen({ window = \"address:0xa\", mode = \"$name\", action = \"set\" })" "$show" \
    && before "$show" 'hl.dsp.focus({ window = "address:0xa" })'; then
    ok "restoring a tiled $name window restores its geometry before showing and focusing it (#481)"
  else bad "restoring a tiled $name window restores its geometry before showing and focusing it (#481) ($(cat "$MOCK/log"))"; fi
  unset DEMIARCH_MAGIC_LAMP_DISABLE
done

# An overlay whose first frame takes longer than the old ~250 ms wait is still used (#481).
setup standard; windows
jq 'map(. + {at: [100, 100], size: [800, 600]})' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
cat > "$work/bin/late-lamp" <<'STUB'
#!/usr/bin/env bash
if [[ ${1:-} == animate ]]; then
  while (( $# )); do
    if [[ $1 == --ready-file ]]; then sleep 0.4; : > "$2"; sleep 0.5; exit 0; fi
    shift
  done
fi
exit 0
STUB
chmod +x "$work/bin/late-lamp"
DEMIARCH_MAGIC_LAMP=1 DEMIARCH_MAGIC_LAMP_BIN=$work/bin/late-lamp "$min" minimize 0xa
if [[ $(tags 0xa) == demiarch-minimized ]] && grep -q 'no_anim' "$MOCK/log"; then
  ok "minimize waits for an overlay whose first frame arrives after ~400 ms (#481)"
else bad "minimize waits for an overlay whose first frame arrives after ~400 ms (#481)"; fi
if grep -A3 '^wait_lamp_ready()' "$min" | grep -q '600' && grep -A3 '^wait_lamp_done()' "$min" | grep -q '3000'; then
  ok "overlay waits are ~600 ms for the first frame and ~3 s for the final frame (#481)"
else bad "overlay waits are ~600 ms for the first frame and ~3 s for the final frame (#481)"; fi
sleep 1.2

# ── border capture and restore handoff (#495) ────────────────────────────────────────────
cat > "$work/bin/fast-lamp" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$MOCK/lamp.log"
exit 0
STUB
chmod +x "$work/bin/fast-lamp"
border_setup() {
  setup standard
  cat > "$MOCK/clients.json" <<'JSON'
[{"address":"0xa","workspace":{"id":1,"name":"1"},"tags":[],"focusHistoryID":0,"floating":true,"monitor":0,"at":[100,100],"size":[800,600]}]
JSON
  echo 0xa > "$MOCK/active"
  echo '[{"id":0,"x":0,"y":0,"width":1920,"height":1080,"scale":1,"transform":0}]' > "$MOCK/monitors.json"
  cat > "$MOCK/options.json" <<'JSON'
{"general:border_size":{"int":3},"decoration:rounding":{"int":7},"decoration:rounding_power":{"float":10.0},
 "plugin:borders-plus-plus:add_borders":{"int":1},"plugin:borders-plus-plus:border_size_1":{"int":-1},
 "plugin:borders-plus-plus:natural_rounding":{"bool":true}}
JSON
  : > "$MOCK/lamp.log"
}
border_cycle() {
  DEMIARCH_MAGIC_LAMP=1 DEMIARCH_MAGIC_LAMP_BIN=$work/bin/fast-lamp "$min" minimize 0xa
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q '^animate minimize' "$MOCK/lamp.log" && break; sleep 0.05; done
  DEMIARCH_MAGIC_LAMP=1 DEMIARCH_MAGIC_LAMP_BIN=$work/bin/fast-lamp "$min" restore 0xa
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q '^animate restore' "$MOCK/lamp.log" && break; sleep 0.05; done
}

border_setup
border_cycle
if grep -q '^capture 0xa --rect 94,94,812,612$' "$MOCK/lamp.log" \
  && grep -q '^animate minimize 0xa --source 94,94,812,612 .*--outer-rounding 38 --rounding-power 10' "$MOCK/lamp.log" \
  && grep -q '^animate restore 0xa --source 94,94,812,612 .*--outer-rounding 38 --rounding-power 10' "$MOCK/lamp.log"; then
  ok "magic-lamp capture includes the window borders on minimize and restore (#495)"
else bad "magic-lamp capture includes the window borders on minimize and restore (#495) ($(cat "$MOCK/lamp.log"))"; fi
if [[ ! -s $run_dir/minimized-frames ]]; then ok "restore forgets the saved border frame (#495)"
else bad "restore forgets the saved border frame (#495)"; fi
if grep -q -- '--hold-file' "$MOCK/lamp.log" && ! grep -q 'sleep' <(sed -n '/^restore()/,/^}/p' "$min"); then
  ok "restore signals the handoff without sleeping; the overlay owns the settle window (#495)"
else bad "restore signals the handoff without sleeping; the overlay owns the settle window (#495)"; fi

border_setup
jq 'map(.at = [2, 2])' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
border_cycle
if grep -q '^capture 0xa --rect 0,0,808,608$' "$MOCK/lamp.log" \
  && grep -q -- '--corner-clip 4,4,0,0' "$MOCK/lamp.log"; then
  ok "border capture is clamped to the monitor (#495)"
else bad "border capture is clamped to the monitor (#495) ($(cat "$MOCK/lamp.log"))"; fi

for opts in missing zero; do
  border_setup
  if [[ $opts == missing ]]; then rm "$MOCK/options.json"
  else echo '{"general:border_size":{"int":0},"decoration:rounding":{"int":0}}' > "$MOCK/options.json"; fi
  border_cycle
  if grep -q '^capture 0xa --rect 100,100,800,600$' "$MOCK/lamp.log" \
    && grep -q '^animate restore 0xa --source 100,100,800,600 ' "$MOCK/lamp.log" \
    && ! grep -q -- '--outer-rounding' "$MOCK/lamp.log"; then
    ok "border capture falls back to the client rect when options are $opts (#495)"
  else bad "border capture falls back to the client rect when options are $opts (#495) ($(cat "$MOCK/lamp.log"))"; fi
done

border_setup
mkdir -p "$work/home/.config/demiarch"
echo '{"borders": false}' > "$work/home/.config/demiarch/magic-lamp.json"
border_cycle
rm -f "$work/home/.config/demiarch/magic-lamp.json"
if grep -q '^capture 0xa --rect 100,100,800,600$' "$MOCK/lamp.log"; then
  ok '"borders": false in magic-lamp.json keeps the plain client capture (#495)'
else bad '"borders": false in magic-lamp.json keeps the plain client capture (#495)'; fi


# ── cursor snap-back after the magic-lamp animation (#539) ────────────────────────────────
# The pointer moves while the animation plays (the stub moves it). A taskbar restore or
# minimize must keep that movement: the position is read after the animation and right
# before the focus dispatch, and that position is put back, not the click position.
cat > "$work/bin/cursor-lamp" <<'STUB'
#!/usr/bin/env bash
# Mock magic-lamp.py: logs its arguments, moves the pointer mid-animation, and signals
# --ready-file (minimize) or --done-file (restore) once the animation is over.
echo "lamp $*" >> "$MOCK/log"
[[ ${1:-} == animate ]] || exit 0
kind=$2
ready='' done_file=''
while (( $# )); do
  case $1 in
    --ready-file) ready=$2 ;;
    --done-file) done_file=$2 ;;
  esac
  shift
done
sleep 0.3
echo '{"x":300,"y":400}' > "$MOCK/cursor.json"
echo "lamp moved cursor to 300,400" >> "$MOCK/log"
sleep 0.3
if [[ $kind == minimize && -n $ready ]]; then : > "$ready"; fi
if [[ $kind == restore && -n $done_file ]]; then : > "$done_file"; fi
echo "lamp $kind animation finished" >> "$MOCK/log"
sleep 0.2
exit 0
STUB
chmod +x "$work/bin/cursor-lamp"

# log_line PATTERN: line number of the first log line containing PATTERN (0 if none).
log_line() { local n; n=$(grep -n -m1 -F -- "$1" "$MOCK/log" | cut -d: -f1); echo "${n:-0}"; }
# ordered A B C...: every pattern occurs, in that order.
ordered() {
  local prev=0 pat n
  for pat in "$@"; do
    n=$(log_line "$pat")
    (( n > prev )) || return 1
    prev=$n
  done
}
cursor_lamp_setup() {
  setup "$1"; windows
  jq 'map(. + {at: [100, 100], size: [800, 600]})' "$MOCK/clients.json" > "$MOCK/c" && mv "$MOCK/c" "$MOCK/clients.json"
  export DEMIARCH_MAGIC_LAMP=1 DEMIARCH_MAGIC_LAMP_BIN=$work/bin/cursor-lamp
}

for mode in standard tiling; do
  # Restore by left-clicking a minimized window.
  cursor_lamp_setup "$mode"
  DEMIARCH_MAGIC_LAMP=0 "$min" minimize 0xb
  echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
  : > "$MOCK/log"
  "$tb" 0xb 1
  if [[ -z $(tags 0xb) && $(active) == 0xb && $(cursor) == 300,400 ]] \
    && ordered 'lamp animate restore 0xb' 'lamp restore animation finished' 'cursorpos 300,400' \
      'hl.dsp.focus({ window = "address:0xb" })' 'cursor.move({ x = 300, y = 400' \
    && ! grep -q 'cursorpos 40,50' "$MOCK/log" && ! grep -q 'cursor.move({ x = 40, y = 50' "$MOCK/log"; then
    ok "taskbar: restoring in $mode keeps cursor movement made during the magic-lamp animation (#539)"
  else
    bad "taskbar: restoring in $mode keeps cursor movement made during the magic-lamp animation (#539) (cursor $(cursor), log: $(tr '\\n' ';' < "$MOCK/log"))"
  fi

  # Minimize by left-clicking the focused window: focus moves to the next window.
  cursor_lamp_setup "$mode"
  : > "$MOCK/log"
  "$tb" 0xa 1
  if [[ $(tags 0xa) == demiarch-minimized && $(cursor) == 300,400 ]] \
    && ordered 'lamp animate minimize 0xa' 'lamp moved cursor to 300,400' 'cursorpos 300,400' \
      'hl.dsp.focus(' 'cursor.move({ x = 300, y = 400' \
    && ! grep -q 'cursorpos 40,50' "$MOCK/log" && ! grep -q 'cursor.move({ x = 40, y = 50' "$MOCK/log"; then
    ok "taskbar: minimizing the focused window in $mode keeps cursor movement made during the animation (#539)"
  else
    bad "taskbar: minimizing the focused window in $mode keeps cursor movement made during the animation (#539) (cursor $(cursor), log: $(tr '\\n' ';' < "$MOCK/log"))"
  fi

  # Right-click restore goes through the same path.
  cursor_lamp_setup "$mode"
  DEMIARCH_MAGIC_LAMP=0 "$min" minimize 0xb
  echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
  : > "$MOCK/log"
  "$tb" 0xb 3
  if [[ -z $(tags 0xb) && $(cursor) == 300,400 ]] && ! grep -q 'cursor.move({ x = 40, y = 50' "$MOCK/log"; then
    ok "taskbar: right-click restore in $mode keeps cursor movement made during the animation (#539)"
  else
    bad "taskbar: right-click restore in $mode keeps cursor movement made during the animation (#539) (cursor $(cursor))"
  fi
done

# Without --keep-cursor, minimize.sh leaves the focus warp alone (hyprbars, key binds).
cursor_lamp_setup standard
DEMIARCH_MAGIC_LAMP=0 "$min" minimize 0xb
echo '{"x":40,"y":50}' > "$MOCK/cursor.json"
: > "$MOCK/log"
"$min" restore 0xb
if [[ $(cursor) == 800,600 ]] && ! grep -q 'cursor.move' "$MOCK/log"; then
  ok "restore without --keep-cursor does not move the cursor back (#539)"
else bad "restore without --keep-cursor does not move the cursor back (#539) (cursor $(cursor))"; fi
if "$min" --keep-cursor restore nonsense >/dev/null 2>&1; then bad "--keep-cursor does not hide a bad address"
else ok "--keep-cursor does not hide a bad address"; fi

# Immediate focus and close still put the pointer back where the click was.
for mode in standard tiling; do
  setup "$mode"; windows
  "$tb" 0xc 1
  if [[ $(active) == 0xc && $(cursor) == 40,50 ]]; then
    ok "taskbar: focusing a window in $mode still leaves the cursor (#539)"
  else bad "taskbar: focusing a window in $mode still leaves the cursor (#539) (cursor $(cursor))"; fi
  setup "$mode"; windows
  "$tb" 0xd 2
  if [[ $(cursor) == 40,50 ]] && grep -q 'window.close({ window = "address:0xd" })' "$MOCK/log"; then
    ok "taskbar: closing a window in $mode still leaves the cursor (#539)"
  else bad "taskbar: closing a window in $mode still leaves the cursor (#539) (cursor $(cursor))"; fi
done

# Right-click minimize of a window that is not focused does not focus anything, so the
# pointer is left alone.
cursor_lamp_setup standard
: > "$MOCK/log"
"$tb" 0xb 3
if [[ $(tags 0xb) == demiarch-minimized && $(cursor) == 300,400 ]] && ! grep -q 'cursor.move' "$MOCK/log"; then
  ok "taskbar: right-click minimize of an unfocused window leaves the moved cursor (#539)"
else bad "taskbar: right-click minimize of an unfocused window leaves the moved cursor (#539) (cursor $(cursor))"; fi

unset DEMIARCH_MAGIC_LAMP DEMIARCH_MAGIC_LAMP_BIN
sleep 0.5

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
