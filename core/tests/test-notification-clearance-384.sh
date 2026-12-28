#!/usr/bin/env bash
# Notification clearance (demiArch #384): notification-clearance.py moves swaync popups
# vertically clear of a panel open in their corner. Panels report the rectangle they cover in
# $XDG_RUNTIME_DIR/demiarch-panel-clearance/; the watcher (or "apply") writes padding for the
# popup side into ~/.config/swaync/demiarch-panel-offset.css, which style.css imports, and
# reloads swaync's CSS. Covers all four corners, top and bottom centre, panels in other
# corners, closing and crashed panels, several panels, tall panels, the reserved bar strips,
# position changes, the watcher lifecycle, the panel hooks, and the session/profile wiring.
# Mock hyprctl and swaync-client. No Hyprland session, no swaync.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
helper=$shared/hypr/notification-clearance.py

work=$(mktemp -d)
pids=()
cleanup() {
  local p
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null; done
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
mkdir -p "$home/.config/swaync" "$home/.config/demiarch" "$mock" "$work/bin" "$run_dir"
ln -s "$shared/swaync/config.json" "$home/.config/swaync/config.json"
ln -s "$shared/swaync/style.css" "$home/.config/swaync/style.css"

cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
if [[ $* == "monitors -j" ]]; then cat "$MOCK/monitors.json"; exit 0; fi
echo "[]"
MOCK
cat > "$work/bin/swaync-client" <<'MOCK'
#!/usr/bin/env bash
printf 'swaync-client %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$work/bin/swaync" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
export MOCK=$mock HOME=$home XDG_CONFIG_HOME=$home/.config XDG_RUNTIME_DIR=$run_dir
export PATH=$work/bin:$PATH
unset HYPRLAND_INSTANCE_SIGNATURE || true

state=$run_dir/demiarch-panel-clearance
offset=$home/.config/swaync/demiarch-panel-offset.css
rendered=$home/.config/demiarch/swaync-config.json

monitors() { # TOP_RESERVED BOTTOM_RESERVED
  printf '[{"id":0,"name":"DP-1","x":0,"y":0,"width":1920,"height":1080,"scale":1,"transform":0,"reserved":[0,%s,0,%s],"focused":true}]\n' "$1" "$2" > "$mock/monitors.json"
}
monitors 44 44

position() { # X Y
  printf '{\n  "positionX": "%s",\n  "positionY": "%s",\n  "notification-window-width": 420\n}\n' "$1" "$2" > "$rendered"
}
position right bottom

# report NAME X Y W H [PID]: a panel rectangle, as track() writes it.
report() {
  local name=$1 pid=${6:-$$} start
  mkdir -p "$state"
  start=$(sed 's/.*) //' "/proc/$pid/stat" | awk '{print $20}')
  printf '{"pid": %s, "start": "%s", "rect": [%s, %s, %s, %s], "monitor": [0, 0, 1920, 1080]}\n' \
    "$pid" "$start" "$2" "$3" "$4" "$5" > "$state/$name.json"
}
clear_reports() { rm -rf "$state"; }
apply() { python3 "$helper" apply; }
offset_is() { # expected padding line, or "base"
  if [[ $1 == base ]]; then
    ! grep -q 'padding-' "$offset" 2>/dev/null
  else
    grep -qxF ".floating-notifications { $1 }" "$offset" 2>/dev/null
  fi
}
show_offset() { printf '    offset: %s\n' "$(tr '\n' ' ' < "$offset" 2>/dev/null)"; }

echo "notification clearance (#384)"

check "style.css imports demiarch-panel-offset.css after its own rules" \
grep -qxF '@import "demiarch-panel-offset.css";' "$shared/swaync/style.css"

corner_case() { # POSX POSY RX RY RW RH EXPECTED
  position "$1" "$2"
  clear_reports
  report panel "$3" "$4" "$5" "$6"
  apply
  offset_is "$7" || { show_offset; return 1; }
}
check "bottom-right notifications move up over a bottom-right panel" \
  corner_case right bottom 1500 520 420 560 "padding-bottom: 524px;"
check "bottom-left notifications move up over a bottom-left panel" \
  corner_case left bottom 0 520 420 560 "padding-bottom: 524px;"
check "top-right notifications move down under a top-right panel" \
  corner_case right top 1500 0 420 560 "padding-top: 524px;"
check "top-left notifications move down under a top-left panel" \
  corner_case left top 0 0 420 560 "padding-top: 524px;"

check "a bottom-left panel does not move bottom-right notifications" \
  corner_case right bottom 0 520 420 560 base
check "a top-right panel does not move bottom-right notifications" \
  corner_case right bottom 1500 0 420 560 base
check "a bottom-right panel does not move top-right notifications" \
  corner_case right top 1500 520 420 560 base
check "a top-left panel does not move bottom-left notifications" \
  corner_case left bottom 0 0 420 560 base

check "top-centre notifications move down under the calendar card" \
  corner_case center top 806 48 308 340 "padding-top: 352px;"
check "top-right notifications ignore the centred calendar card" \
  corner_case right top 806 48 308 340 base
check "bottom-centre notifications move up over a bottom-centre panel" \
  corner_case center bottom 750 680 420 400 "padding-bottom: 364px;"
check "bottom-centre notifications ignore a bottom-right panel" \
  corner_case center bottom 1500 520 420 560 base

position right bottom
clear_reports
report panel 1500 520 420 560
apply
shifted() { offset_is "padding-bottom: 524px;"; }
check "panel open shifts" shifted
rm -f "$state/panel.json"
apply
check "closing the panel restores the base gap" offset_is base

sleep 30 &
dead=$!
pids+=("$dead")
report crashed 1500 520 420 560 "$dead"
apply
check "a panel that is still running shifts" shifted
kill -9 "$dead" 2>/dev/null
wait "$dead" 2>/dev/null
apply
crashed_clean() { offset_is base && [[ ! -e $state/crashed.json ]]; }
check "a crashed panel (dead PID) is dropped and the base gap restored" crashed_clean

report reused 1500 520 420 560 $$
sed -i 's/"start": "[0-9]*"/"start": "1"/' "$state/reused.json"
apply
check "a reused PID with another start time is treated as gone" offset_is base
clear_reports

report short 1500 780 420 300
report tall 1500 380 420 700
apply
check "several panels in the corner: the tallest one decides" offset_is "padding-bottom: 664px;"
clear_reports

monitors 44 0
report panel 1500 520 420 560
apply
check "no reserved bottom strip (bar hidden): padding is reach + gap" offset_is "padding-bottom: 568px;"
monitors 44 44
clear_reports
report huge 1500 0 420 1080
apply
check "a full-height panel is capped so popups stay on screen" offset_is "padding-bottom: 864px;"
clear_reports

report low 1500 1040 420 40
apply
check "a panel no taller than the bar strip keeps the base gap" offset_is base
clear_reports

: > "$mock/log"
# A stand-in process named swaync, so the helper sees swaync running and reloads its CSS.
cp /usr/bin/sleep "$work/bin/swaync"
"$work/bin/swaync" 60 &
fake_swaync=$!
pids+=("$fake_swaync")
sleep 0.2
report panel 1500 520 420 560
apply
apply
check "swaync CSS is reloaded once per change" \
  bash -c '[[ $(grep -c -- "-rs" "$1/log") -eq 1 ]]' _ "$mock"
kill "$fake_swaync" 2>/dev/null
wait "$fake_swaync" 2>/dev/null
clear_reports
apply

report panel 1500 520 420 560
position right bottom
apply
check "bottom-right with a bottom-right panel shifts" shifted
bash "$shared/hypr/notifications.sh" set top-right >/dev/null 2>&1
check "notifications.sh render after a position change recomputes (top-right: no shift)" offset_is base
bash "$shared/hypr/notifications.sh" set bottom-left >/dev/null 2>&1
check "notifications.sh set to bottom-left with a bottom-right panel restores the base gap" offset_is base
bash "$shared/hypr/notifications.sh" set bottom-right >/dev/null 2>&1
check "notifications.sh set back to bottom-right shifts again" shifted
clear_reports
apply

rm -f "$offset"
bash "$shared/hypr/notifications.sh" start >/dev/null 2>&1 || true
check "notifications.sh start creates the offset file" test -f "$offset"

python3 "$helper" watch >/dev/null 2>&1 &
watcher=$!
pids+=("$watcher")
sleep 0.8
report panel 1500 520 420 560
sleep 1.2
check "the watcher shifts while a panel is open" shifted
python3 "$helper" watch >/dev/null 2>&1 &
second=$!
pids+=("$second")
sleep 0.3
check "a second watcher exits on the single-instance lock" bash -c '! kill -0 "$1" 2>/dev/null' _ "$second"
kill "$watcher"
wait "$watcher" 2>/dev/null
check "stopping the watcher restores the base gap" offset_is base
clear_reports

hooked() { grep -q 'track_panel_clearance' "$1"; }
check "CornerPanelWindow (sound, bluetooth, network) reports its rectangle" hooked "$shared/hypr/demiarch_gtk.py"
check "the calendar card reports its rectangle" hooked "$shared/hypr/calendar-panel.py"
check "the updater reports its rectangle" hooked "$shared/hypr/demiarch-updater.py"
check "corner menus report their rectangle" hooked "$shared/hypr/demiarch_menu.py"
check "the app launcher reports its rectangle" hooked "$shared/hypr/app-launcher.py"

gtk_track_reports() {
  python3 - "$shared/hypr" <<'PY'
import glob, importlib.machinery, importlib.util, json, os, sys
hypr = sys.argv[1]
sys.path.insert(0, hypr)
loader = importlib.machinery.SourceFileLoader("nc", os.path.join(hypr, "notification-clearance.py"))
spec = importlib.util.spec_from_loader("nc", loader)
nc = importlib.util.module_from_spec(spec)
loader.exec_module(nc)
assert nc.anchored_rect("southeast", 420, 560, (0, 0, 1920, 1080)) == (1500, 520, 420, 560)
assert nc.anchored_rect("northwest", 420, 560, (0, 0, 1920, 1080)) == (0, 0, 420, 560)
assert nc.anchored_rect("bottom-left", 420, 560, (0, 0, 1920, 1080)) == (0, 520, 420, 560)
assert nc.anchored_rect("north", 308, 340, (0, 0, 1920, 1080)) == (806, 0, 308, 340)
import demiarch_gtk as dg
win = dg.CornerPanelWindow("Sound", width=420, height=560, anchor="southeast", app_id="sound")
win.show_all()
from gi.repository import Gtk, GLib
state = os.path.join(os.environ["XDG_RUNTIME_DIR"], "demiarch-panel-clearance")
def pump(ms=500):
    end = GLib.get_monotonic_time() + ms * 1000
    while GLib.get_monotonic_time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
pump()
reports = glob.glob(os.path.join(state, "*.json"))
assert reports, "corner panel did not report"
data = json.load(open(reports[0]))
x, y, w, h = data["rect"]
mx, my, mw, mh = data["monitor"]
# Floating corner popups open PANEL_CORNER_GAP (8px) inside the corner (#536).
gap = dg.PANEL_CORNER_GAP
assert x + w == mx + mw - gap and y + h == my + mh - gap, data
win.hide()
pump()
assert not glob.glob(os.path.join(state, "*.json")), "hidden panel still reported"
win.destroy()
PY
}
if [[ -n ${DISPLAY:-} ]]; then
  check "anchored rectangles, and CornerPanelWindow reports while shown and clears when hidden (GTK)" gtk_track_reports
else
  echo "  SKIP  CornerPanelWindow GTK check (no display)"
fi

check "autostart.lua starts the watcher" grep -q 'notification-clearance.py watch' "$shared/hypr/autostart.lua"
for d in floating tiling; do
  check "$d profile links notification-clearance.py" \
    grep -q 'shared/hypr/notification-clearance.py:hypr/notification-clearance.py' "$repo/desktops/$d/profile.conf"
done
check "session daemon table tracks the watcher" \
  grep -q '^notification clearance watcher|script|notification-clearance.py|watch|' "$repo/lib/session-daemons.sh"
check "live session refresh starts the watcher" \
  grep -q 'python3 "$clearance" watch' "$repo/lib/desktop.sh"


# ── private runtime and state directories (audit) ─────────────────────────────────────────
uid=$(id -u)
fallback=/tmp/demiarch-runtime-$uid
fallback_preexisting=0
[[ -e $fallback || -L $fallback ]] && fallback_preexisting=1

fallback_used() {
  local rt=$work/fallback-home
  mkdir -p "$rt"
  env -u XDG_RUNTIME_DIR HOME=$rt XDG_CONFIG_HOME=$rt/.config python3 "$helper" apply || return 1
  [[ -d $fallback && ! -L $fallback ]] || return 1
  [[ $(stat -c '%a %u' "$fallback") == "700 $uid" ]] || { stat -c '%a %u' "$fallback"; return 1; }
  [[ $(stat -c '%a %u' "$fallback/$state_name") == "700 $uid" ]] || { stat -c '%a %u' "$fallback/$state_name"; return 1; }
}
state_name=demiarch-panel-clearance
if (( fallback_preexisting )); then
  echo "  SKIP  unset XDG_RUNTIME_DIR fallback ($fallback already exists)"
else
  check "unset XDG_RUNTIME_DIR uses /tmp/demiarch-runtime-<uid> with mode 0700" fallback_used
fi

symlink_state_refused() {
  local rt=$work/sym-run target=$work/sym-target
  mkdir -p "$rt" "$target"
  chmod 700 "$target"
  ln -s "$target" "$rt/$state_name"
  XDG_RUNTIME_DIR=$rt python3 "$helper" apply || return 1
  # Nothing is written through the symlink, and the link stays a link.
  [[ -L $rt/$state_name ]] || return 1
  [[ -z $(ls -A "$target") ]] || { ls -A "$target"; return 1; }
  # A report written by a panel does not follow it either.
  python3 - "$shared/hypr" "$rt" <<'PY' || return 1
import importlib.machinery, importlib.util, os, sys
hypr, rt = sys.argv[1:3]
os.environ["XDG_RUNTIME_DIR"] = rt
loader = importlib.machinery.SourceFileLoader("nc", os.path.join(hypr, "notification-clearance.py"))
nc = importlib.util.module_from_spec(importlib.util.spec_from_loader("nc", loader))
loader.exec_module(nc)
nc.write_report(object(), (0, 0, 10, 10), (0, 0, 1920, 1080))
PY
  [[ -z $(ls -A "$target") ]]
}
check "a symlinked state directory is refused and not written through" symlink_state_refused

symlink_lock_refused() {
  local rt=$work/lock-run victim=$work/lock-victim rc=0
  mkdir -p "$rt"
  printf 'untouched\n' > "$victim"
  ln -s "$victim" "$rt/demiarch-panel-clearance.$uid.lock"
  XDG_RUNTIME_DIR=$rt timeout 5 python3 "$helper" watch >/dev/null 2>&1 || rc=$?
  [[ $rc -ne 0 && $rc -ne 124 ]] || { echo "watch rc=$rc"; return 1; }
  [[ $(cat "$victim") == untouched ]] || return 1
  [[ -L $rt/demiarch-panel-clearance.$uid.lock ]]
}
check "a symlinked lock file is refused and its target is not touched" symlink_lock_refused

foreign_state_tightened() {
  local rt=$work/mode-run
  mkdir -p "$rt/$state_name"
  chmod 755 "$rt/$state_name"
  XDG_RUNTIME_DIR=$rt python3 "$helper" apply || return 1
  [[ $(stat -c '%a' "$rt/$state_name") == 700 ]]
}
check "an owned state directory with group/other access is tightened to 0700" foreign_state_tightened

offset_mode() {
  [[ $(stat -c '%a' "$offset") == 644 ]] || { stat -c '%a' "$offset"; return 1; }
  ! compgen -G "$home/.config/swaync/.demiarch-panel-offset-*" >/dev/null
}
check "the offset file is mode 0644 and leaves no temp files" offset_mode

check "app-launcher.py set_anchor() re-reports the drawer when it is mapped" \
  bash -c 'awk "/def set_anchor\(self, new_anchor\)/ { f = 1 } f && /def prewarm_icons/ { exit } f" "$1" | grep -q "_demiarch_clearance_refresh" && awk "/def set_anchor\(self, new_anchor\)/ { f = 1 } f && /def prewarm_icons/ { exit } f" "$1" | grep -q "self.get_mapped()"' _ "$shared/hypr/app-launcher.py"

if (( ! fallback_preexisting )); then rm -rf "$fallback"; fi

# ───────────────────────────── defunct (zombie) panel processes (#532) ──
# os.kill(pid, 0) and the start time still succeed for a zombie, so a panel whose process has
# exited but has not been reaped by its parent used to count as open.
position right bottom
clear_reports
python3 -c '
import os, sys, time
pid = os.fork()
if pid == 0:
    os._exit(0)
with open(sys.argv[1], "w") as f:
    f.write(str(pid))
time.sleep(60)
' "$work/zombie.pid" &
zombie_parent=$!
pids+=("$zombie_parent")
for _ in $(seq 50); do [[ -s $work/zombie.pid ]] && break; sleep 0.1; done
zombie=$(cat "$work/zombie.pid" 2>/dev/null)
zombie_is_zombie() { [[ -n $zombie ]] && [[ $(sed 's/.*) //' "/proc/$zombie/stat" | awk '{print $1}') == Z ]]; }
check "zombie panel: the test process really is a zombie (Z)" zombie_is_zombie
report zombied 1500 520 420 560 "$zombie"
apply
zombie_clean() { offset_is base && [[ ! -e $state/zombied.json ]]; }
check "zombie panel: a defunct panel process is dropped and the base gap restored" zombie_clean
kill "$zombie_parent" 2>/dev/null
wait "$zombie_parent" 2>/dev/null
clear_reports

# _alive() directly, with /proc/<pid>/stat mocked so the command name holds spaces and
# parentheses, for the Z, X and x states, and live states that stay alive.
alive_states() {
  python3 - "$helper" <<'PY'
import builtins, importlib.util, io, os, sys
spec = importlib.util.spec_from_file_location("notification_clearance", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
pid = os.getpid()
real_open = builtins.open
state = {"value": "S"}
def fake_open(path, *args, **kwargs):
    if path == f"/proc/{pid}/stat":
        tail = " 1 %d %d 0 -1 4194560" % (pid, pid)
        return io.StringIO("%d (we ird) ) name) %s%s\n" % (pid, state["value"], tail))
    return real_open(path, *args, **kwargs)
builtins.open = fake_open
results = {}
for value in ("S", "R", "Z", "X", "x"):
    state["value"] = value
    results[value] = mod._alive(pid, None)
builtins.open = real_open
expected = {"S": True, "R": True, "Z": False, "X": False, "x": False}
if results != expected:
    print(results)
    sys.exit(1)
PY
}
check "zombie panel: _alive() is false for Z, X and x with spaces and parentheses in comm" alive_states

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
