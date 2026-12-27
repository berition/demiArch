#!/usr/bin/env bash
# Tests for #390: automatic updates, off by default. "demiarch auto-update" (and
# "demiarch update auto") show, turn on, and turn off the setting, saved as
# DEMIARCH_AUTO_UPDATE in /etc/demiarch/state.conf. Turning it on enables the system timer
# demiarch-auto-update.timer; "run" (what the timer starts) updates only while the setting
# is on. The Update window in the Settings Hub has the same switch. Mocked system paths
# through DEMIARCH_DESTDIR and a stub demiarch update; no real systemd timer.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
demiarch=$repo/bin/demiarch
updater=$repo/desktops/shared/hypr/demiarch-updater.py

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

root=$work/root
state=$root/etc/demiarch/state.conf
units=$root/etc/systemd/system
link=$units/timers.target.wants/demiarch-auto-update.timer
calls=$work/update-calls

fresh() {
  rm -rf "$root"
  mkdir -p "$root/etc/demiarch" "$root/var/lib/pacman" "$root/run"
  : > "$calls"
}

run() { env DEMIARCH_DESTDIR="$root" "$@"; }
auto() { run "$demiarch" auto-update "$@"; }

status_is() { auto status | grep -qx "Auto-update: $1"; }
timer_is() { auto status | grep -qx "Timer: $1"; }

fresh
check "default: no saved setting reads as off" status_is off
check "default: the timer is disabled" timer_is disabled

get_is_off() { [[ $(auto get) == off ]]; }
check "default: get prints off" get_is_off

default_named() { auto status | grep -qx "Default: off"; }
check "default: status names the default" default_named

last_is_none() { auto last | grep -qx none; }
check "default: last is none" last_is_none

json_off() { auto status --json | grep -q '"auto_update": "off"'; }
check "default: status --json reports off" json_off

nothing_written() { [[ ! -e $state && ! -e $link ]]; }
check "default: reading status writes nothing" nothing_written

# An existing install with other saved values and no DEMIARCH_AUTO_UPDATE stays off.
printf 'DEMIARCH_CHANNEL="staging"\nDEMIARCH_VERSION="0.1.25"\n' > "$state"
check "existing install without the setting stays off" status_is off
printf 'DEMIARCH_AUTO_UPDATE="yes please"\n' >> "$state"
check "an unknown saved value reads as off" status_is off

fresh
check "enable turns it on" auto enable
check "enable: status says on" status_is on

saved_on() { grep -qx 'DEMIARCH_AUTO_UPDATE="on"' "$state"; }
check "enable: saved in state.conf" saved_on
check "enable: the timer is enabled" timer_is enabled

link_exists() { [[ -L $link ]]; }
check "enable: the timer enable link exists" link_exists

timer_unit_daily() {
  grep -qx "OnCalendar=daily" "$units/demiarch-auto-update.timer" &&
    grep -qx "Persistent=true" "$units/demiarch-auto-update.timer"
}
check "enable: the timer unit is daily and persistent" timer_unit_daily

service_runs_auto() { grep -q 'auto-update run$' "$units/demiarch-auto-update.service"; }
check "enable: the service runs auto-update run" service_runs_auto

last_turned_on() { auto last | grep -q "turned on$"; }
check "enable: last records it" last_turned_on
check "enable twice is idempotent" auto enable

still_on_one_link() { [[ $(auto get) == on && $(find "$units" -type l | wc -l) -eq 1 ]]; }
check "enable twice: still on with one link" still_on_one_link

dry_disable_changes_nothing() {
  auto disable --dry-run | grep -q "^Would turn automatic updates off" && [[ $(auto get) == on ]]
}
check "disable --dry-run changes nothing" dry_disable_changes_nothing
check "disable turns it off" auto disable
check "disable: status says off" status_is off

link_removed() { [[ ! -e $link ]]; }
check "disable: the timer link is removed" link_removed
check "disable: timer disabled" timer_is disabled
check "disable twice is idempotent" auto disable
check "disable twice: still off" status_is off

check "toggle turns it on" auto toggle
check "toggle: on" status_is on
check "toggle again turns it off" auto toggle
check "toggle: off" status_is off
check "on is enable" auto on
check "on: on" status_is on
check "reset goes back to off" auto reset
check "reset: off" status_is off

off_is_disable() {
  auto on >/dev/null && auto off >/dev/null && [[ $(auto get) == off ]]
}
check "off is disable" off_is_disable

update_auto_matches() {
  [[ $(run "$demiarch" update auto status) == "$(auto status)" ]]
}
check "demiarch update auto status matches" update_auto_matches

update_auto_enable() { run "$demiarch" update auto enable; }
check "demiarch update auto enable turns it on" update_auto_enable
check "update auto: on" status_is on

update_auto_disable() { run "$demiarch" update auto disable; }
check "demiarch update auto disable turns it off" update_auto_disable
check "update auto: off" status_is off

unknown_fails() { ! auto bogus >/dev/null 2>&1; }
check "unknown command fails" unknown_fails

dry_status_fails() { ! auto status --dry-run >/dev/null 2>&1; }
check "--dry-run with status fails" dry_status_fails

dry_enable_stays_off() {
  auto enable --dry-run | grep -q "^Would turn automatic updates on" &&
    [[ $(auto get) == off && ! -e $link ]]
}
check "enable --dry-run on a fresh machine stays off" dry_enable_stays_off

# Other saved state survives a change.
fresh
printf 'DEMIARCH_CHANNEL="staging"\nDEMIARCH_USER="alex"\n' > "$state"
auto enable >/dev/null
keeps_other_values() {
  grep -qx 'DEMIARCH_CHANNEL="staging"' "$state" && grep -qx 'DEMIARCH_USER="alex"' "$state"
}
check "enable keeps the other saved values" keeps_other_values

# run: stub the update tool through a copied toolbox so nothing real is updated.
stub=$work/toolbox
rm -rf "$stub"
mkdir -p "$stub"
cp -a "$repo/." "$stub/"
cat > "$stub/tools/update" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$CALLS"
exit "${STUB_RC:-0}"
STUB
chmod +x "$stub/tools/update"
sauto() { env DEMIARCH_DESTDIR="$root" CALLS="$calls" "$stub/bin/demiarch" auto-update "$@"; }

fresh
sauto run >/dev/null
no_calls() { [[ ! -s $calls ]]; }
check "run while off does not update" no_calls
sauto enable >/dev/null
sauto run >/dev/null
ran_yes() { [[ $(cat "$calls") == "--yes" ]]; }
check "run while on runs demiarch update --yes" ran_yes
recorded_finished() { [[ $(sauto last) == *" finished" ]]; }
check "run while on records finished" recorded_finished

: > "$calls"
touch "$root/var/lib/pacman/db.lck"
sauto run >/dev/null
check "run skips while pacman is busy" no_calls
recorded_busy() { sauto last | grep -q "skipped: pacman busy$"; }
check "run records the busy skip" recorded_busy
rm -f "$root/var/lib/pacman/db.lck"

: > "$calls"
env STUB_RC=3 DEMIARCH_DESTDIR="$root" CALLS="$calls" "$stub/bin/demiarch" auto-update run >/dev/null
rc=$?
failed_rc() { [[ $rc -eq 3 ]]; }
check "a failed update makes run fail" failed_rc
recorded_failed() { sauto last | grep -q "failed (exit 3)$"; }
check "a failed update is recorded" recorded_failed

sauto disable >/dev/null
: > "$calls"
sauto run >/dev/null
check "run after disable does not update" no_calls

# Headless GTK: the Update window's switch.
if command -v xvfb-run >/dev/null && python3 -c 'import gi' 2>/dev/null; then
  fresh
  cat > "$work/gtk.py" <<EOF
import importlib.util, os, sys, time
spec = importlib.util.spec_from_file_location("upd", "$updater")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Gtk = mod._import_gtk()[2]

def pump(until, ms=8000):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if until():
            return True
        time.sleep(0.02)
    return until()

def cards_of(box):
    cards = []
    for child in box.get_children():
        if "demiarch-updater-card" not in child.get_style_context().list_classes():
            continue
        kinds = []
        def walk(w):
            if isinstance(w, Gtk.Switch):
                kinds.append("switch")
            elif isinstance(w, Gtk.Container):
                for c in w.get_children():
                    walk(c)
        walk(child)
        cards.append(kinds)
    return cards

w = mod.UpdaterWindow(preview_state="initial")
assert isinstance(w.auto_update_switch, Gtk.Switch), "no automatic updates switch"
assert not w.auto_update_switch.get_active(), "switch is not off by default"
assert mod.read_auto_update_status()["auto_update"] == "off"

parent = w.auto_update_card.get_parent()
cards = cards_of(parent)
assert sum(1 for c in cards if "switch" in c) == 1, cards
assert not mod.auto_update_card_edges(cards), cards
assert mod.auto_update_card_edges([["label", "switch"], ["switch"]]), "edge rule check is broken"
# The switch is the only control at the bottom of its card, and neither neighbour has one.
idx = [i for i, c in enumerate(cards) if "switch" in c][0]
assert idx > 0 and "switch" not in cards[idx - 1], cards
assert idx + 1 == len(cards) or "switch" not in cards[idx + 1], cards

w.auto_update_switch.set_active(True)
assert pump(lambda: not w.auto_update_busy and mod.read_auto_update_status()["auto_update"] == "on"), "switch on did not save"
assert w.auto_update_switch.get_active()
w.auto_update_switch.set_active(False)
assert pump(lambda: not w.auto_update_busy and mod.read_auto_update_status()["auto_update"] == "off"), "switch off did not save"
assert not w.auto_update_switch.get_active()
w.win.destroy()
print("GTK_OK")
EOF
  gtk_ui() {
    local out
    out=$(env DEMIARCH_DESTDIR="$root" DEMIARCH_COMMAND="$demiarch" xvfb-run -a python3 "$work/gtk.py" 2>&1) \
      || { printf '%s\n' "$out"; return 1; }
    grep -qx GTK_OK <<< "$out" || { printf '%s\n' "$out"; return 1; }
    [[ $(auto get) == off && ! -e $link ]]
  }
  check "GTK3 Update window: switch present, off by default, saves on and off, no adjacent toggle edges" gtk_ui
else
  echo "  SKIP  GTK3 Update window (xvfb-run or PyGObject missing)"
fi

printf '\nPassed: %d, Failed: %d\n' "$passed" "$failed"
(( failed == 0 ))
