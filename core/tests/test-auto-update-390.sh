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
sleepers=$work/sleepers
: > "$sleepers"
cleanup() {
  local pid
  while read -r pid; do [[ -z $pid ]] || kill "$pid" 2>/dev/null || true; done < "$sleepers"
  for pid in $(jobs -p); do kill "$pid" 2>/dev/null || true; done
  rm -rf "$work"
}
trap cleanup EXIT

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
# STUB_DETACH: leave a background process running, as the log-out notification does.
if [[ -n ${STUB_DETACH:-} ]]; then sleep 30 & echo $! >> "$STUB_DETACH"; fi
# STUB_HOLD: stay in the update until the file exists.
while [[ -n ${STUB_HOLD:-} && ! -e $STUB_HOLD ]]; do sleep 0.1; done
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

# Lock fd leak: a background process left by the update must not keep the auto-update lock.
sauto enable >/dev/null
: > "$calls"
env STUB_DETACH="$sleepers" DEMIARCH_DESTDIR="$root" CALLS="$calls" "$stub/bin/demiarch" auto-update run >/dev/null
sleep 0.2
: > "$calls"
second_out=$(sauto run 2>&1)
second_run_not_skipped() {
  [[ $(cat "$calls") == "--yes" ]] && ! grep -q "already running" <<< "$second_out" &&
    [[ $(sauto last) == *" finished" ]]
}
check "a background process left by the update does not hold the auto-update lock" second_run_not_skipped
while read -r pid; do kill "$pid" 2>/dev/null || true; done < "$sleepers"
: > "$sleepers"

# Shared update lock: a manual or Update window "demiarch update" holds
# $DEMIARCH_DESTDIR/run/demiarch-update.lock while it runs, before pacman starts.
ulock=$root/run/demiarch-update.lock
: > "$calls"
mkdir -p "$root/run"
exec 6>"$ulock"
flock -n 6
sauto run >/dev/null
check "run skips while a manual update holds the update lock" no_calls
recorded_update_busy() { sauto last | grep -q "skipped: update already running$"; }
check "run records the update-already-running skip" recorded_update_busy
exec 6>&-
: > "$calls"
sauto run >/dev/null
check "run updates again once the update lock is free" ran_yes

# While the automatic update runs, it holds the shared update lock.
hold=$work/release-stub
rm -f "$hold"
: > "$calls"
env STUB_HOLD="$hold" DEMIARCH_DESTDIR="$root" CALLS="$calls" "$stub/bin/demiarch" auto-update run > "$work/auto-hold.out" 2>&1 &
auto_pid=$!
for _ in $(seq 50); do [[ -s $calls ]] && break; sleep 0.1; done
auto_holds_update_lock() {
  [[ -s $calls ]] || return 1
  ! flock -n "$ulock" true
}
check "the automatic update holds the update lock while it runs" auto_holds_update_lock
touch "$hold"
wait "$auto_pid"
auto_releases_update_lock() { flock -n "$ulock" true; }
check "the automatic update releases the update lock when it ends" auto_releases_update_lock
rm -f "$hold"

# The real "demiarch update": shared lock, the hand-over to the new toolbox, and the
# detached log-out notification.
# shellcheck source=core/lib/state.sh
source "$repo/lib/state.sh"
real=$work/real; export real
rtb=$real/lib/demiarch
rroot=$real/root
rstubs=$real/stubs
remote=$real/remote
mkdir -p "$rtb" "$rstubs" "$rroot/etc/demiarch" "$rroot/var/lib/pacman" "$rroot/run" "$real/home"
printf '%s:x:%s:%s::%s:/bin/bash\n' "$(id -un)" "$(id -u)" "$(id -g)" "$real/home" > "$real/passwd"
toolbox_copy "$repo" "$rtb"
chmod -R u+w "$rtb"
rulock=$rroot/run/demiarch-update.lock

# The stub bodies are written literally on purpose.
# shellcheck disable=SC2016
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$rstubs/$1"; chmod +x "$rstubs/$1"; }
# shellcheck disable=SC2016
stub pacman 'case $1 in -Q) echo "linux 6.12.1.arch1-1" ;; esac
exit 0'
stub snapper 'exit 1'
stub uname 'echo 6.12.1-arch1-1'
# shellcheck disable=SC2016
stub getent '[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$real/passwd"; else cat "$real/passwd"; fi'

# A local repository standing in for GitHub, with a newer toolbox (VERSION 9.9.9).
mkdir -p "$remote"
cp -a "$repo" "$remote/core"
echo 9.9.9 > "$remote/core/VERSION"
git -C "$remote" init -q -b main
git -C "$remote" -c user.name=t -c user.email=t@t add -A
git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release 9.9.9"
git -C "$remote" -c user.name=t -c user.email=t@t tag -a v9.9.9 -m v9.9.9
git -C "$remote" archive --prefix=Demiarch-test/ -o "$real/remote.tar.gz" HEAD
mkdir -p "$remote/releases/download/v9.9.9"
printf '%s  Demiarch-9.9.9.tar.gz\n' "$(sha256sum "$real/remote.tar.gz" | cut -d' ' -f1)" \
  > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
DEMIARCH_STATE_FILE=$rroot/etc/demiarch/state.conf state_set \
  DEMIARCH_PROFILE=standard DEMIARCH_USER="$(id -un)" DEMIARCH_REPO_URL="$remote" DEMIARCH_REF=main

# rupdate [ARGS...]: the real update tool on the fake machine, from the release tag, no rebuild.
rupdate() {
  env -u DEMIARCH_UPDATE_LOCKED -u DEMIARCH_UPDATE_REEXEC \
    PATH="$rstubs:$PATH" HOME="$real/home" \
    DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
    DEMIARCH_REPO_URL="$remote" DEMIARCH_UPDATE_TARBALL_URL="file://$real/remote.tar.gz" \
    DEMIARCH_DESTDIR="$rroot" DEMIARCH_TOOLBOX_DIR="$rtb" DEMIARCH_NO_SUDO=1 \
    NO_COLOR=1 "$rtb/bin/demiarch" update --ref v9.9.9 --no-converge --yes "$@" < /dev/null
}

# Hold the lock, as an update in its download or snapshot step does (no pacman lock).
exec 6>"$rulock"
flock -n 6
held_out=$(rupdate --no-sync --no-pacman 2>&1); held_rc=$?
second_update_refused() {
  [[ $held_rc -ne 0 ]] && grep -q "another demiArch update is already running" <<< "$held_out"
}
check "demiarch update refuses to run while another update holds the update lock" second_update_refused
dry_out=$(rupdate --no-sync --no-pacman --dry-run 2>&1); dry_rc=$?
dry_run_not_blocked() { [[ $dry_rc -eq 0 ]] && ! grep -q "already running" <<< "$dry_out"; }
check "demiarch update --dry-run is not blocked by the update lock" dry_run_not_blocked
exec 6>&-

free_out=$(rupdate --no-sync --no-pacman 2>&1); free_rc=$?
update_runs_when_free() { [[ $free_rc -eq 0 ]] || { printf '%s\n' "$free_out"; return 1; }; }
check "demiarch update runs when the update lock is free" update_runs_when_free
lock_released_after_update() { flock -n "$rulock" true; }
check "demiarch update releases the update lock when it ends" lock_released_after_update

# Sync and hand over to the new toolbox (DEMIARCH_UPDATE_REEXEC=1): no waiting for itself.
hand_out=$(rupdate 2>&1); hand_rc=$?
handover_keeps_lock() {
  if [[ $hand_rc -eq 0 ]] && grep -q "now running demiArch 9.9.9" <<< "$hand_out" &&
    ! grep -q "already running" <<< "$hand_out"; then return 0; fi
  printf '%s\n' "$hand_out"
  return 1
}
check "the hand-over to the new toolbox keeps the update lock without waiting for itself" handover_keeps_lock
check "the update lock is free after the hand-over" lock_released_after_update

# The detached log-out notification (notify-send --wait) must not keep the update lock.
uid=$(id -u)
mkdir -p "$real/run/$uid/hypr/sig-live" "$real/home/.config/hypr" "$real/modules/6.12.1-arch1-1"
python3 -c 'import socket,sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()' \
  "$real/run/$uid/bus" "$real/run/$uid/wayland-1" "$real/run/$uid/hypr/sig-live/.socket.sock"
# shellcheck disable=SC2016
stub hyprctl 'if [[ $1 == version ]]; then
  printf "{\\n    \"commit\": \"%s\",\\n    \"abiHash\": \"%s\"\\n}\\n" "$(cat "$real/running-commit")" "$(cat "$real/running-abi")"
fi'
# shellcheck disable=SC2016
stub Hyprland 'printf "{\\n    \"commit\": \"%s\",\\n    \"abiHash\": \"%s\"\\n}\\n" "$(cat "$real/installed-commit")" "$(cat "$real/installed-abi")"'
# shellcheck disable=SC2016
stub notify-send 'printf "%s\\n" "$*" >> "$real/notify-calls"
for a in "$@"; do [[ $a == --wait ]] && exec -a dm390notify sleep 30; done
exit 0'
# shellcheck disable=SC2016
stub pacman 'case $1 in
  -Q) cat "$real/versions" ;;
  -Syu|-Syuu|-Su|-Suu) [[ -f $real/versions.after ]] && cp "$real/versions.after" "$real/versions" ;;
esac
exit 0'
printf 'linux 6.12.1.arch1-1\nhyprland 0.57.2-1\n' > "$real/versions"
printf 'linux 6.12.1.arch1-1\nhyprland 0.58.0-1\n' > "$real/versions.after"
echo aaaaaaa1111 > "$real/running-commit"; echo abi-1 > "$real/running-abi"
echo bbbbbbb2222 > "$real/installed-commit"; echo abi-1 > "$real/installed-abi"
rm -f "$real/notify-calls"
relog_out=$(unset XDG_RUNTIME_DIR HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY
  export DEMIARCH_RUN_USER_ROOT="$real/run" DEMIARCH_MODULES_DIR="$real/modules"
  rupdate --no-sync 2>&1); relog_rc=$?
for _ in $(seq 50); do [[ -s $real/notify-calls ]] && break; sleep 0.1; done
relog_shown() {
  if [[ $relog_rc -eq 0 ]] && grep -q -- "--wait" "$real/notify-calls"; then return 0; fi
  printf '%s\n' "$relog_out"; cat "$real/notify-calls" 2>/dev/null
  return 1
}
check "an update that needs a log out shows the waiting notification" relog_shown
relog_does_not_hold_lock() {
  pgrep -f '^dm390notify' >/dev/null || { echo "notification not waiting"; return 1; }
  flock -n "$rulock" true
}
check "the waiting log-out notification does not hold the update lock" relog_does_not_hold_lock
for pid in $(pgrep -f '^dm390notify'); do kill "$pid" 2>/dev/null || true; done

# A background process started by the rebuild (such as the Brave policy refresh) must not
# keep the shared update lock after a manual "demiarch update" has finished. The sleeper's
# output is detached so the update does not wait for it, but it keeps every other inherited fd.
cp "$rtb/tools/rebuild" "$real/rebuild.saved"
cat > "$rtb/tools/rebuild" <<'EOF'
#!/usr/bin/env bash
# Stands in for the rebuild; leaves a detached sleeper that keeps every inherited fd.
sleep 30 </dev/null >/dev/null 2>&1 &
echo "$!" >> "$STUB_SLEEPERS"
: > "$STUB_REBUILD_RAN"
EOF
chmod +x "$rtb/tools/rebuild"
rm -f "$real/rebuild-ran"
rebuild_out=$(env -u DEMIARCH_UPDATE_LOCKED -u DEMIARCH_UPDATE_REEXEC   PATH="$rstubs:$PATH" HOME="$real/home"   DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest   DEMIARCH_REPO_URL="$remote" DEMIARCH_UPDATE_TARBALL_URL="file://$real/remote.tar.gz"   DEMIARCH_DESTDIR="$rroot" DEMIARCH_TOOLBOX_DIR="$rtb" DEMIARCH_NO_SUDO=1   STUB_SLEEPERS="$sleepers" STUB_REBUILD_RAN="$real/rebuild-ran"   NO_COLOR=1 "$rtb/bin/demiarch" update --ref v9.9.9 --no-sync --yes < /dev/null 2>&1); rebuild_rc=$?
rebuild_ran() {
  if [[ $rebuild_rc -eq 0 && -e $real/rebuild-ran ]]; then return 0; fi
  printf '%s\n' "$rebuild_out"
  return 1
}
check "a manual demiarch update runs the rebuild" rebuild_ran
rebuild_sleeper_does_not_hold_lock() {
  local pid alive=1
  while read -r pid; do [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null && alive=0; done < "$sleepers"
  (( alive == 0 )) || { echo "rebuild sleeper not running"; return 1; }
  flock -n "$rulock" true
}
check "a background process left by the rebuild does not hold the update lock" rebuild_sleeper_does_not_hold_lock
while read -r pid; do [[ -z $pid ]] || kill "$pid" 2>/dev/null || true; done < "$sleepers"
: > "$sleepers"
cp "$real/rebuild.saved" "$rtb/tools/rebuild"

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
