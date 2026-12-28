#!/usr/bin/env bash
# swaync control center gap to demiarch-bar (demiArch #414): the notification panel sat with a
# large vertical gap above the bottom bar. swaync's control center is a layer-shell surface
# with exclusive zone 0 (control-center-exclusive-zone defaults to true), so the compositor
# already keeps it clear of the bars' reserved strips. Its control-center-margin-* values are
# GTK margins inside that area, so a margin that also includes the bar height counts the bar
# twice. This checks that the control center keeps the same small gap from the bottom bar as
# from the top bar, in the shipped template and in the config notifications.sh renders for
# every popup position, and that the #384 panel clearance only moves the popups.
# Mock hyprctl and swaync-client. No Hyprland session, no swaync.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
shipped=$shared/swaync/config.json
style=$shared/swaync/style.css
script=$shared/hypr/notifications.sh
clearance=$shared/hypr/notification-clearance.py

work=$(mktemp -d)
panel_pid=
cleanup() {
  [[ -z $panel_pid ]] || kill "$panel_pid" 2>/dev/null
  rm -rf "$work"
}
trap cleanup EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

home=$work/home
mock=$work/mock
run_dir=$work/run
mkdir -p "$home/.config/swaync" "$home/.config/demiarch" "$mock" "$run_dir"
ln -s "$shipped" "$home/.config/swaync/config.json"
ln -s "$style" "$home/.config/swaync/style.css"
printf '#!/usr/bin/env bash\nexit 0\n' > "$mock/swaync-client"
printf '#!/usr/bin/env bash\nexit 0\n' > "$mock/swaync"
printf '#!/usr/bin/env bash\nexit 0\n' > "$mock/notify-send"
chmod +x "$mock/swaync-client" "$mock/swaync" "$mock/notify-send"
export HOME=$home XDG_CONFIG_HOME=$home/.config XDG_RUNTIME_DIR=$run_dir
export PATH="$mock:$PATH"
unset HYPRLAND_INSTANCE_SIGNATURE || true

# geometry CONFIG TOP_RESERVED BOTTOM_RESERVED
# Prints the gap between the control center and the top bar, and between it and the bottom
# bar, for a 1080px tall screen. The control center surface respects exclusive zones, so it
# spans the area between the reserved strips; fit-to-screen fills it between the margins.
geometry() {
  python3 - "$@" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
top_reserved, bottom_reserved = int(sys.argv[2]), int(sys.argv[3])
if not c.get("fit-to-screen", True):
    sys.exit("fit-to-screen is off; geometry model does not apply")
surface_bottom = 1080 - bottom_reserved
panel_top = top_reserved + int(c.get("control-center-margin-top", 0))
panel_bottom = surface_bottom - int(c.get("control-center-margin-bottom", 0))
print(panel_top - top_reserved, surface_bottom - panel_bottom)
PY
}

gaps_are() { # CONFIG TOP_RESERVED BOTTOM_RESERVED TOP_GAP BOTTOM_GAP
  local got
  got=$(geometry "$1" "$2" "$3") || return 1
  [[ $got == "$4 $5" ]] || { echo "gaps: $got, expected $4 $5"; return 1; }
}

bar_height=$(sed -n 's/^BAR_HEIGHT[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p' \
  "$shared/hypr/demiarch-bar.py" | head -n 1)
bar_height_numeric() { [[ $bar_height =~ ^[0-9]+$ ]]; }
check "demiarch-bar reports its bar height" bar_height_numeric

margins_match() {
  python3 - "$1" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
top = c.get("control-center-margin-top", 0)
bottom = c.get("control-center-margin-bottom", 0)
right = c.get("control-center-margin-right", 0)
assert c.get("control-center-exclusive-zone", True) is True, "control center must respect bars"
assert c.get("control-center-positionX") == "right", c.get("control-center-positionX")
assert c.get("control-center-positionY") == "bottom", c.get("control-center-positionY")
assert c.get("fit-to-screen", True) is True
assert top == bottom == right, (top, bottom, right)
assert 0 < bottom <= 16, bottom
PY
}
check "shipped config: control center margins match on the top, bottom and right" \
  margins_match "$shipped"

no_css_margin() {
  ! awk '/^\.control-center \{/ { f = 1 } f && /margin/ { found = 1 } f && /^\}/ { f = 0 }
         END { exit found ? 0 : 1 }' "$style"
}
check "style: the control center adds no CSS margin of its own" no_css_margin

# Both bars reserve their height (auto-hide off).
check "both bars shown: 12px gap below the top bar and above the bottom bar" \
  gaps_are "$shipped" "$bar_height" "$bar_height" 12 12
# Bars hidden or auto-hidden reserve nothing; the panel keeps the same edge gap.
check "bars hidden: the same 12px gap at the top and bottom screen edges" \
  gaps_are "$shipped" 0 0 12 12
check "only the bottom bar reserves space: gaps stay 12px" \
  gaps_are "$shipped" 0 "$bar_height" 12 12
check "only the top bar reserves space: gaps stay 12px" \
  gaps_are "$shipped" "$bar_height" 0 12 12

rendered=$home/.config/demiarch/swaync-config.json
for p in bottom-right top-right bottom-left top-left top-center bottom-center; do
  rendered_gaps() {
    bash "$script" set "$p" >/dev/null || return 1
    margins_match "$rendered" || return 1
    gaps_are "$rendered" "$bar_height" "$bar_height" 12 12
  }
  check "rendered config for popups $p: control center keeps 12px gaps to both bars" \
    rendered_gaps
done
bash "$script" set bottom-right >/dev/null

# ── panel clearance (#384) leaves the control center margins alone ────────────────────────
offset=$home/.config/swaync/demiarch-panel-offset.css
cat > "$mock/hyprctl" <<'MOCK'
#!/usr/bin/env bash
if [[ ${1:-} == monitors ]]; then
  printf '%s' '[{"id":0,"name":"eDP-1","x":0,"y":0,"width":1920,"height":1080,'
  printf '%s\n' '"scale":1.0,"transform":0,"reserved":[0,44,0,44],"focused":true}]'
fi
exit 0
MOCK
chmod +x "$mock/hyprctl"

bash "$script" render >/dev/null
python3 "$clearance" apply >/dev/null 2>&1
no_panel_offset() {
  [[ ! -s $offset ]] || ! grep -q 'padding' "$offset"
}
check "no panel open: the clearance offset adds no popup padding" no_panel_offset
check "no panel open: rendered control center keeps 12px gaps to both bars" \
  gaps_are "$rendered" "$bar_height" "$bar_height" 12 12

sleep 60 &
panel_pid=$!
mkdir -p "$run_dir/demiarch-panel-clearance"
python3 - "$run_dir/demiarch-panel-clearance/panel.json" "$panel_pid" <<'PY'
import json, sys
pid = int(sys.argv[2])
start = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[19]
json.dump({"pid": pid, "start": int(start), "rect": [1500, 680, 420, 400],
           "monitor": [0, 0, 1920, 1080]}, open(sys.argv[1], "w"))
PY
python3 "$clearance" apply >/dev/null 2>&1
panel_moves_popups_only() {
  grep -q 'padding-bottom' "$offset" || { cat "$offset" 2>/dev/null; return 1; }
  ! grep -q 'control-center' "$offset"
}
check "panel open in the corner: clearance pads the popups and not the control center" \
  panel_moves_popups_only
check "panel open in the corner: control center keeps 12px gaps to both bars" \
  gaps_are "$rendered" "$bar_height" "$bar_height" 12 12
kill "$panel_pid" 2>/dev/null; wait "$panel_pid" 2>/dev/null; panel_pid=
rm -f "$run_dir/demiarch-panel-clearance/panel.json"
python3 "$clearance" apply >/dev/null 2>&1
check "panel closed again: the clearance offset is cleared" no_panel_offset
check "panel closed again: control center keeps 12px gaps to both bars" \
  gaps_are "$rendered" "$bar_height" "$bar_height" 12 12

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
