#!/usr/bin/env bash
# Regression tests for #448: tiled windows keep their order when switching from Tiling to
# Floating and back. Runs core/tools/mode against a mock hyprctl that models Hyprland 0.57.2's
# dwindle and master insertion (a newly tiled window splits the focused tiled window, on the
# side chosen by preselect or the pointer; master appends slaves) and swaps. No Hyprland.
#
#   core/tests/test-tiling-order-448.sh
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
# State in $MOCK: clients.json (windows), layout.json (per-workspace dwindle trees or master
# lists, focus, preselect, pointer), options. Dispatches are logged to $MOCK/log.
echo "hyprctl $*" >> "$MOCK/log"
if [[ ${1:-} == -j ]]; then shift; fi
case ${1:-} in
  clients) python3 "$MOCK/model.py" clients ;;
  monitors) cat "$MOCK/monitors.json" ;;
  activewindow) python3 "$MOCK/model.py" activewindow ;;
  getoption) python3 "$MOCK/model.py" getoption "${2:-}" ;;
  dispatch) python3 "$MOCK/model.py" dispatch "${2:-}" ;;
  reload) python3 "$MOCK/model.py" reload ;;
esac
exit 0
MOCK
chmod +x "$work/bin/hyprctl"
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/bin/pkill"
chmod +x "$work/bin/pkill"

cat > "$work/mock-model.py" <<'PY'
import json, os, re, sys
M = os.environ["MOCK"]
def load(n, d=None):
    try:
        return json.load(open(os.path.join(M, n)))
    except Exception:
        return d
def save(n, v):
    json.dump(v, open(os.path.join(M, n), "w"))

GAP = 8
AREAS = {}  # workspace -> (x, y, w, h)

def area(ws):
    mons = load("monitors.json", [])
    lay = load("layout.json", {})
    mon = lay.get("wsmon", {}).get(ws, 0)
    m = mons[mon]
    r = m.get("reserved", [0, 0, 0, 0])
    return [m["x"] + r[0], m["y"] + r[1], m["width"] - r[0] - r[2], m["height"] - r[1] - r[3]]

def clients():
    return load("clients.json", [])
def find(cl, a):
    return next((c for c in cl if c["address"] == a), None)
def ws_of(c):
    return str(c["workspace"]["id"])

def layout_boxes(lay, ws, cl):
    """Compute boxes for tiled windows of ws from the layout model."""
    boxes = {}
    ax, ay, aw, ah = area(ws)
    if lay["name"] == "dwindle":
        tree = lay["trees"].get(ws)
        def rec(n, x, y, w, h):
            if n is None:
                return
            if n[0] == "leaf":
                boxes[n[1]] = [x, y, w, h]
                return
            if n[0] == "v":
                rec(n[1], x, y, w / 2, h); rec(n[2], x + w / 2, y, w / 2, h)
            else:
                rec(n[1], x, y, w, h / 2); rec(n[2], x, y + h / 2, w, h / 2)
        rec(tree, ax, ay, aw, ah)
    elif lay["name"] == "master":
        lst = lay["lists"].get(ws, [])
        if not lst:
            return boxes
        masters, slaves = lst[:1], lst[1:]
        orient = lay.get("orientation", "center")
        if orient == "center" and len(slaves) < lay.get("need", 3):
            orient = lay.get("fallback", "left")
        if not slaves and orient != "center":
            boxes[masters[0]] = [ax, ay, aw, ah]
            return boxes
        if orient in ("left", "right"):
            mw = aw * 0.5 if slaves else aw
            mx = ax if orient == "left" else ax + aw - mw
            sx = ax + mw if orient == "left" else ax
            for i, a in enumerate(masters):
                boxes[a] = [mx, ay + ah * i / len(masters), mw, ah / len(masters)]
            for i, a in enumerate(slaves):
                boxes[a] = [sx, ay + ah * i / len(slaves), aw - mw, ah / len(slaves)]
        elif orient == "center":
            mw = aw * 0.5
            boxes[masters[0]] = [ax + (aw - mw) / 2, ay, mw, ah]
            right_first = lay.get("fallback", "left") == "right"
            L, R = [], []
            for i, a in enumerate(slaves):
                (R if (i % 2 == 0) == right_first else L).append(a)
            for i, a in enumerate(L):
                boxes[a] = [ax, ay + ah * i / len(L), (aw - mw) / 2, ah / len(L)]
            for i, a in enumerate(R):
                boxes[a] = [ax + (aw + mw) / 2, ay + ah * i / len(R), (aw - mw) / 2, ah / len(R)]
    g = GAP / 2
    for a, b in boxes.items():
        boxes[a] = [round(b[0] + g), round(b[1] + g), round(b[2] - GAP), round(b[3] - GAP)]
    return boxes

def sync(lay, cl):
    for ws in set(list(lay.get("trees", {})) + list(lay.get("lists", {})) + [ws_of(c) for c in cl]):
        for a, b in layout_boxes(lay, ws, cl).items():
            c = find(cl, a)
            if c is not None and not c["floating"]:
                c["at"], c["size"] = b[:2], b[2:]

def leaves(n):
    if n is None: return []
    if n[0] == "leaf": return [n[1]]
    return leaves(n[1]) + leaves(n[2])

def d_remove(n, a):
    if n is None: return None
    if n[0] == "leaf": return None if n[1] == a else n
    l, r = d_remove(n[1], a), d_remove(n[2], a)
    if l is None: return r
    if r is None: return l
    return [n[0], l, r]

def d_insert(lay, ws, a, cl):
    tree = lay["trees"].get(ws)
    if tree is None or not leaves(tree):
        lay["trees"][ws] = ["leaf", a]
        return
    focus = lay.get("focus")
    fc = find(cl, focus) if focus else None
    on = None
    if fc is not None and not fc["floating"] and focus != a and ws_of(fc) == ws and focus in leaves(tree):
        on = focus
    if on is None:
        px, py = lay.get("pointer", [0, 0])
        best = None
        for l in leaves(tree):
            c = find(cl, l)
            cx, cy = c["at"][0] + c["size"][0] / 2, c["at"][1] + c["size"][1] / 2
            d = (cx - px) ** 2 + (cy - py) ** 2
            if best is None or d < best[0]:
                best = (d, l)
        on = best[1]
    pre = lay.get("preselect")
    lay["preselect"] = None
    boxes = layout_boxes(lay, ws, cl)
    bx, by, bw, bh = boxes[on]
    vertical = bh > bw  # splitTop when taller than wide
    if pre in ("l", "r"):
        vertical = False
    elif pre in ("u", "d"):
        vertical = True
    if pre in ("l", "u"):
        new_first = True
    elif pre in ("r", "d"):
        new_first = False
    else:
        px, py = lay.get("pointer", [0, 0])
        new_first = (py < by + bh / 2) if vertical else (px < bx + bw / 2)
    kids = [["leaf", a], ["leaf", on]] if new_first else [["leaf", on], ["leaf", a]]
    node = ["h" if vertical else "v", kids[0], kids[1]]
    def rep(n):
        if n[0] == "leaf":
            return node if n[1] == on else n
        return [n[0], rep(n[1]), rep(n[2])]
    lay["trees"][ws] = rep(tree)

def m_remove(lay, ws, a):
    lst = lay["lists"].get(ws, [])
    if a in lst:
        lst.remove(a)
    lay["lists"][ws] = lst

def m_insert(lay, ws, a):
    lay["lists"].setdefault(ws, []).append(a)

def remove(lay, c):
    ws = ws_of(c)
    if lay["name"] == "dwindle":
        lay["trees"][ws] = d_remove(lay["trees"].get(ws), c["address"])
    elif lay["name"] == "master":
        m_remove(lay, ws, c["address"])

def insert(lay, c, cl):
    ws = ws_of(c)
    if lay["name"] == "dwindle":
        d_insert(lay, ws, c["address"], cl)
    elif lay["name"] == "master":
        m_insert(lay, ws, c["address"])

def in_layout(lay, c):
    ws = ws_of(c)
    if lay["name"] == "dwindle":
        return c["address"] in leaves(lay["trees"].get(ws))
    return c["address"] in lay["lists"].get(ws, [])

def set_floating(lay, cl, c, fl):
    if c["floating"] == fl:
        return
    if not c["floating"]:
        remove(lay, c)
    c["floating"] = fl
    if not fl:
        insert(lay, c, cl)

def swap(lay, a, b):
    for key in ("trees", "lists"):
        for ws, v in lay.get(key, {}).items():
            if key == "lists":
                lay[key][ws] = [b if x == a else a if x == b else x for x in v]
            else:
                def rep(n):
                    if n is None: return None
                    if n[0] == "leaf":
                        return ["leaf", b] if n[1] == a else ["leaf", a] if n[1] == b else n
                    return [n[0], rep(n[1]), rep(n[2])]
                lay[key][ws] = rep(v)

def mode():
    try:
        return open(os.path.join(M, "mode")).read().strip()
    except Exception:
        return "tiling"

op = sys.argv[1]
lay = load("layout.json", {})
cl = clients()
if op == "add":
    a, ws = sys.argv[2], sys.argv[3]
    floating = len(sys.argv) > 4 and sys.argv[4] == "float"
    c = {"address": a, "at": [100, 100], "size": [800, 600], "floating": floating, "mapped": True,
         "hidden": False, "fullscreen": 0, "pinned": False, "monitor": 0,
         "workspace": {"id": int(ws), "name": ws}, "tags": []}
    cl.append(c)
    if not floating:
        insert(lay, c, cl)
    sync(lay, cl); save("layout.json", lay); save("clients.json", cl)
    sys.exit(0)
if op == "close":
    c = find(cl, sys.argv[2])
    if c is not None:
        if not c["floating"]:
            remove(lay, c)
        cl.remove(c)
    sync(lay, cl); save("layout.json", lay); save("clients.json", cl)
    sys.exit(0)
if op == "movews":
    c = find(cl, sys.argv[2])
    if c is not None:
        if not c["floating"]:
            remove(lay, c)
        c["workspace"] = {"id": int(sys.argv[3]), "name": sys.argv[3]}
        if not c["floating"]:
            insert(lay, c, cl)
    sync(lay, cl); save("layout.json", lay); save("clients.json", cl)
    sys.exit(0)
if op == "set":
    c = find(cl, sys.argv[2])
    if c is not None:
        c[sys.argv[3]] = json.loads(sys.argv[4])
    save("clients.json", cl)
    sys.exit(0)
if op == "focus":
    lay["focus"] = sys.argv[2]
    save("layout.json", lay)
    sys.exit(0)
if op == "order":
    out = {}
    for ws in sorted(set(list(lay.get("trees", {})) + list(lay.get("lists", {})))):
        if lay["name"] == "dwindle":
            out[ws] = leaves(lay["trees"].get(ws))
        else:
            out[ws] = lay["lists"].get(ws, [])
    print(json.dumps(out, separators=(",", ":")))
    sys.exit(0)

if op == "clients":
    sync(lay, cl); print(json.dumps(cl))
elif op == "activewindow":
    f = lay.get("focus")
    print(json.dumps({"address": f} if f else {}))
elif op == "getoption":
    k = sys.argv[2]
    if k == "general:layout":
        print(json.dumps({"str": lay["name"]}))
    elif k == "master:orientation":
        print(json.dumps({"str": lay.get("orientation", "center")}))
    elif k == "master:center_master_fallback":
        print(json.dumps({"str": lay.get("fallback", "left")}))
    elif k == "master:slave_count_for_center_master":
        print(json.dumps({"int": lay.get("need", 3)}))
    else:
        print("{}")
elif op == "reload":
    # Windows that open rules apply to: nothing changes state on reload itself.
    pass
elif op == "dispatch":
    d = sys.argv[2]
    m = re.search(r'address:(0x[0-9a-fA-F]+)', d)
    c = find(cl, m.group(1)) if m else None
    if "window.float(" in d and c is not None:
        if 'action = "unset"' in d:
            set_floating(lay, cl, c, False)
        elif 'action = "set"' in d:
            set_floating(lay, cl, c, True)
    elif "window.swap(" in d and c is not None:
        t = re.search(r'target = "address:(0x[0-9a-fA-F]+)"', d)
        if t:
            swap(lay, c["address"], t.group(1))
    elif "focus(" in d:
        if c is not None:
            lay["focus"] = c["address"]
        w = re.search(r'workspace = "([^"]+)"', d)
        if w:
            lay.setdefault("active", {})["ws"] = w.group(1)
    elif "layout(" in d:
        p = re.search(r'preselect ([lrud])', d)
        if p:
            lay["preselect"] = p.group(1)
    sync(lay, cl)
    save("layout.json", lay); save("clients.json", cl)
PY

export MOCK=$work/mock
order_file=$work/run/demiarch/tiling-order.json

run_mode() {
  env PATH="$work/bin:$PATH" HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" \
    XDG_STATE_HOME="$work/state" XDG_RUNTIME_DIR="$work/run" DEMIARCH_ROOT="$repo" \
    HYPRLAND_INSTANCE_SIGNATURE=test "$mode_tool" "$@" >/dev/null 2>"$work/err"
}

# setup LAYOUT MODE: fresh session
setup() {
  rm -rf "$MOCK" "$work/run" "$work/state" "$work/home/.local"
  mkdir -p "$MOCK" "$work/run/demiarch" "$work/state/demiarch"
  cp "$work/mock-model.py" "$MOCK/model.py"
  printf '%s\n' "$2" > "$work/state/demiarch/desktop-mode"
  printf '%s\n' "$2" > "$MOCK/mode"
  echo '[{"id":0,"name":"DP-1","x":0,"y":0,"width":1920,"height":1080,"scale":1,"focused":true,"reserved":[0,40,0,48],"activeWorkspace":{"id":1,"name":"1"}},
        {"id":1,"name":"DP-2","x":1920,"y":0,"width":1920,"height":1080,"scale":1,"focused":false,"reserved":[0,40,0,48],"activeWorkspace":{"id":2,"name":"2"}}]' > "$MOCK/monitors.json"
  jq -n --arg l "$1" '{name:$l, trees:{}, lists:{}, focus:null, pointer:[1500,900], wsmon:{"1":0,"2":1,"3":0,"4":1}}' > "$MOCK/layout.json"
  echo '[]' > "$MOCK/clients.json"
  : > "$MOCK/log"
}

model() { python3 "$MOCK/model.py" "$@"; }

# open ADDR WS [float]: a new window; tiled windows join the layout
open_win() { model add "$1" "$2" "${3:-}"; }
setmode() { printf '%s\n' "$1" > "$MOCK/mode"; }
order() { model order; }
switch_to() { run_mode "$1"; setmode "$1"; }

check_order() {
  local got
  got=$(order)
  if [[ $got == "$1" ]]; then ok "$2"; else bad "$2 (got $got, want $1)"; fi
}

# dwindle
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1; open_win 0xa4 1
model focus 0xa1
model dispatch 'hl.dsp.window.swap({ window = "address:0xa1", target = "address:0xa4" })'
model dispatch 'hl.dsp.window.swap({ window = "address:0xa2", target = "address:0xa3" })'
before=$(order)
echo "initial $before"
switch_to floating
if [[ $(jq -c '.workspaces["1"] | keys' "$order_file" 2>/dev/null) == '["0xa1","0xa2","0xa3","0xa4"]' ]]; then
  ok "leaving Tiling saves the tiled windows of the workspace"
else bad "leaving Tiling saves the tiled windows of the workspace ($(cat "$order_file" 2>&1))"; fi
model focus 0xa3
switch_to tiling
echo "after $(order)"
check_order "$before" "dwindle: switching back to Tiling restores the tiled order"

saved_keys() { jq -c --arg ws "$1" '.workspaces[$ws] // {} | keys' "$order_file" 2>/dev/null; }
clients_json() { python3 "$MOCK/model.py" clients; }

# master
setup master tiling
open_win 0xb1 1; open_win 0xb2 1; open_win 0xb3 1; open_win 0xb4 1; open_win 0xb5 1
model dispatch 'hl.dsp.window.swap({ window = "address:0xb1", target = "address:0xb4" })'
model dispatch 'hl.dsp.window.swap({ window = "address:0xb2", target = "address:0xb5" })'
before=$(order)
switch_to floating
model focus 0xb3
switch_to tiling
check_order "$before" "master: switching back to Tiling restores the master list order"

# multiple workspaces
setup dwindle tiling
open_win 0xc1 1; open_win 0xc2 1; open_win 0xc3 1
open_win 0xd1 2; open_win 0xd2 2; open_win 0xd3 2; open_win 0xd4 2
model dispatch 'hl.dsp.window.swap({ window = "address:0xc1", target = "address:0xc3" })'
model dispatch 'hl.dsp.window.swap({ window = "address:0xd1", target = "address:0xd4" })'
model dispatch 'hl.dsp.window.swap({ window = "address:0xd2", target = "address:0xd3" })'
before=$(order)
switch_to floating
if [[ $(saved_keys 1) == '["0xc1","0xc2","0xc3"]' && $(saved_keys 2) == '["0xd1","0xd2","0xd3","0xd4"]' ]]; then
  ok "multiple workspaces are each saved"
else bad "multiple workspaces are each saved ($(cat "$order_file" 2>&1))"; fi
model focus 0xc2
switch_to tiling
check_order "$before" "multiple workspaces: each keeps its own tiled order"

# closed window while in Floating
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1; open_win 0xa4 1
model dispatch 'hl.dsp.window.swap({ window = "address:0xa1", target = "address:0xa4" })'
before=$(order)
switch_to floating
model close 0xa3
switch_to tiling
want=${before/\"0xa3\",/}
check_order "$want" "closed window while in Floating drops out and the rest keep their order"

# new window opened in Floating
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1
model dispatch 'hl.dsp.window.swap({ window = "address:0xa1", target = "address:0xa3" })'
before=$(order)
switch_to floating
open_win 0xa9 1 float
switch_to tiling
got=$(order)
if [[ $got == *'"0xa9"]'* && ${got/,\"0xa9\"/} == "$before" ]]; then
  ok "new window opened in Floating is placed after the saved windows"
else bad "new window opened in Floating is placed after the saved windows (before $before, got $got)"; fi

# window moved to another workspace while in Floating
setup dwindle tiling
open_win 0xc1 1; open_win 0xc2 1; open_win 0xc3 1
open_win 0xd1 2; open_win 0xd2 2
model dispatch 'hl.dsp.window.swap({ window = "address:0xc1", target = "address:0xc3" })'
before=$(order)
switch_to floating
model movews 0xc2 2
switch_to tiling
got=$(order)
ws1=$(jq -c '."1"' <<< "$got"); ws2=$(jq -c '."2"' <<< "$got")
if [[ $ws1 == "$(jq -c '."1" | map(select(. != "0xc2"))' <<< "$before")" ]] \
   && [[ $(jq -c '.[0:2]' <<< "$ws2") == "$(jq -c '."2"' <<< "$before")" && $ws2 == *'"0xc2"'* ]]; then
  ok "window moved to another workspace while in Floating leaves the old order and goes after the saved windows"
else bad "window moved to another workspace while in Floating (before $before, got $got)"; fi

# floating, pinned and special-workspace windows are not part of the tiled order
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1
open_win 0xf1 1 float
open_win 0xf2 1 float; model set 0xf2 pinned true
open_win 0xf3 1; model movews 0xf3 -98
model set 0xf3 workspace '{"id":-98,"name":"special:magic"}'
switch_to floating
if [[ $(saved_keys 1) == '["0xa1","0xa2","0xa3"]' ]] && ! grep -q '0xf' "$order_file"; then
  ok "floating, pinned and special-workspace windows are excluded from the saved tiled order"
else bad "floating, pinned and special-workspace windows are excluded from the saved tiled order ($(cat "$order_file" 2>&1))"; fi

# workspace with a fullscreen tiled window
setup dwindle tiling
open_win 0xc1 1; open_win 0xc2 1; open_win 0xc3 1
open_win 0xd1 2; open_win 0xd2 2
model set 0xc2 fullscreen 2
switch_to floating
if [[ $(jq -c '.workspaces | has("1")' "$order_file") == false && $(saved_keys 2) == '["0xd1","0xd2"]' ]]; then
  ok "workspace with a fullscreen tiled window is not saved"
else bad "workspace with a fullscreen tiled window is not saved ($(cat "$order_file" 2>&1))"; fi
model set 0xc2 fullscreen 0
: > "$MOCK/log"
switch_to tiling
if ! grep -E 'preselect|window\.swap|float\(\{ action = "set"' "$MOCK/log" | grep -qE '0xc[123]'; then
  ok "workspace with a fullscreen tiled window is left alone when returning to Tiling"
else bad "workspace with a fullscreen tiled window is left alone when returning to Tiling"; fi

# missing or damaged state file
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1
switch_to floating
rm -f "$order_file"
if switch_to tiling && [[ $(clients_json | jq -c '[.[] | .floating] | unique') == '[false]' ]]; then
  ok "missing tiling-order.json: switching back to Tiling still works"
else bad "missing tiling-order.json: switching back to Tiling still works"; fi
setup dwindle tiling
open_win 0xa1 1; open_win 0xa2 1; open_win 0xa3 1
switch_to floating
printf '%s\n' '{not json' > "$order_file"
if switch_to tiling && [[ $(clients_json | jq -c '[.[] | .floating] | unique') == '[false]' ]]; then
  ok "damaged tiling-order.json is a safe no-op and every window is tiled"
else bad "damaged tiling-order.json is a safe no-op and every window is tiled"; fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
