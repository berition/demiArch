#!/usr/bin/env bash
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# shellcheck disable=SC2034  # rc and sig_rc are read inside the eval checks
# demiarch-bar startup and upgrade (#278 follow-up): bar.sh restart replaces a running Waybar
# with demiarch-bar, starts demiarch-bar when no bar runs unless the session is hidden, bar.sh
# start logs startup output to bar.log and clears a stale hidden marker, and demiarch-bar.py
# registers Unix signals through GLibUnix without PyGIDeprecationWarning. Mock pgrep, pkill and
# python3 in a temporary HOME. No Hyprland, no display.
#
#   core/tests/test-demiarch-bar-startup.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
bar=$repo/desktops/shared/hypr/bar.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run/demiarch-bar"
state=$work/run/demiarch-bar.hidden
hide=$work/home/.config/hypr/bar.hide
log=$work/run/demiarch-bar/bar.log

# Mock process table: $work/bar-running and $work/waybar-running mark which bar is up.
cat > "$work/bin/pgrep" <<MOCK
#!/bin/sh
for a in "\$@"; do last=\$a; done
case "\$last" in
  waybar) [ -f "$work/waybar-running" ] ;;
  *demiarch-bar*) [ -f "$work/bar-running" ] ;;
  *) exit 1 ;;
esac
MOCK
cat > "$work/bin/pkill" <<MOCK
#!/bin/sh
printf '%s\n' "\$*" >> "$work/pkill-log"
for a in "\$@"; do last=\$a; done
case "\$last" in
  waybar) rm -f "$work/waybar-running" ;;
  *demiarch-bar*)
    case " \$* " in
      *" -TERM "*) rm -f "$work/bar-running" ;;
    esac ;;
esac
exit 0
MOCK
cat > "$work/bin/python3" <<MOCK
#!/bin/sh
printf '%s\n' "\$*" >> "$work/python-log"
echo "mock demiarch-bar startup stderr" >&2
echo "mock demiarch-bar startup stdout"
touch "$work/bar-running"
MOCK
chmod +x "$work/bin/pgrep" "$work/bin/pkill" "$work/bin/python3"

run_bar() {
  env HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" XDG_RUNTIME_DIR="$work/run" \
    PATH="$work/bin:$PATH" bash "$bar" "$@" > "$work/out" 2> "$work/err"
}

reset_case() {
  rm -f "$work/bar-running" "$work/waybar-running" "$work/pkill-log" "$work/python-log" \
    "$state" "$hide" "$log" "$work/run/demiarch-bar/pid" "$work/out" "$work/err"
  rm -rf "$work/run/demiarch-bar"
  mkdir -p "$work/run/demiarch-bar"
}

launched() { grep -q 'demiarch-bar\.py run' "$work/python-log" 2>/dev/null; }

# ── restart ──
reset_case
touch "$work/waybar-running"
run_bar restart; rc=$?
sleep 0.2
check "restart: upgrading from a running Waybar stops Waybar" \
  '[[ $rc == 0 ]] && [[ ! -e $work/waybar-running ]] && grep -q -- "-x .*waybar\|waybar" "$work/pkill-log"'
check "restart: upgrading from a running Waybar starts demiarch-bar" 'launched'
check "restart: the upgraded bar starts visible" '[[ ! -e $state ]]'

reset_case
touch "$work/bar-running"
run_bar restart; rc=$?
sleep 0.2
check "restart: a running demiarch-bar is stopped with SIGTERM and started again" \
  '[[ $rc == 0 ]] && grep -q -- "-TERM" "$work/pkill-log" && launched'

reset_case
touch "$work/bar-running" "$state"
run_bar restart; rc=$?
sleep 0.2
check "restart: a running hidden demiarch-bar comes back hidden" \
  '[[ $rc == 0 ]] && launched && [[ -e $state ]]'

reset_case
run_bar restart; rc=$?
sleep 0.2
check "restart: with no bar running and not hidden, demiarch-bar starts" \
  '[[ $rc == 0 ]] && launched && [[ ! -e $state ]]'

reset_case
touch "$state"
run_bar restart; rc=$?
sleep 0.2
check "restart: with no bar running and the runtime hidden marker set, nothing starts" \
  '[[ $rc == 0 ]] && ! launched && [[ -e $state ]]'

reset_case
touch "$hide"
run_bar restart; rc=$?
sleep 0.2
check "restart: with no bar running and bar.hide present, nothing starts" \
  '[[ $rc == 0 ]] && ! launched'

reset_case
touch "$work/waybar-running" "$hide"
run_bar restart; rc=$?
sleep 0.2
check "restart: a running Waybar is replaced even when bar.hide is present, and stays hidden" \
  '[[ $rc == 0 ]] && [[ ! -e $work/waybar-running ]] && launched && [[ -e $state ]]'

# ── start ──
reset_case
touch "$state"
run_bar start; rc=$?
sleep 0.3
check "start: clears a stale runtime hidden marker so the bar comes up visible" \
  '[[ $rc == 0 ]] && launched && [[ ! -e $state ]]'

reset_case
touch "$hide"
run_bar start; rc=$?
sleep 0.3
check "start: bar.hide still starts the bar hidden" '[[ $rc == 0 ]] && launched'

reset_case
run_bar start; rc=$?
sleep 0.3
check "start: startup stderr and stdout go to \$XDG_RUNTIME_DIR/demiarch-bar/bar.log" \
  '[[ $rc == 0 ]] && grep -q "mock demiarch-bar startup stderr" "$log" && grep -q "mock demiarch-bar startup stdout" "$log"'
check "start: startup output does not leak to the caller" \
  '! grep -q "mock demiarch-bar" "$work/out" && ! grep -q "mock demiarch-bar" "$work/err"'
check "start: the launch is not redirected to /dev/null" \
  '! grep -q ">/dev/null 2>&1 &" "$bar"'

# A stale pid file naming a dead process must not count as running.
reset_case
printf '%s\n' 999999 > "$work/run/demiarch-bar/pid"
run_bar start; rc=$?
sleep 0.3
check "start: a stale pid file does not stop the bar from starting" '[[ $rc == 0 ]] && launched'

# ── signals ──
check "signals: _setup_signals no longer calls GLib.unix_signal_add directly" \
  '! grep -q "GLib\.unix_signal_add(GLib.PRIORITY_DEFAULT, signal\." "$repo/desktops/shared/hypr/demiarch-bar.py"'

/usr/bin/python3 - "$repo/desktops/shared/hypr/demiarch-bar.py" > "$work/signals.out" 2>&1 <<'PY'
import importlib.util
import signal
import sys
import types
import warnings

spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
bar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bar)

import gi
from gi.repository import GLib

calls = []

def recorder(label):
    def add(*args):
        calls.append((label, args))
        return 7
    return add

failures = 0

def expect(name, cond):
    global failures
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failures += 1

# GLibUnix available: no deprecated GLib.unix_signal_add call, no PyGIDeprecationWarning.
try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix
    have_unix = True
except (ImportError, ValueError):
    have_unix = False

if have_unix:
    saved = {n: getattr(GLibUnix, n, None) for n in ("signal_add", "signal_add_full")}
    # Prefer signal_add when the binding exposes the priority-taking form.
    GLibUnix.signal_add = recorder("signal_add")
    GLibUnix.signal_add_full = recorder("signal_add_full")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for sig in (signal.SIGUSR1, signal.SIGUSR2, signal.SIGTERM, signal.SIGINT):
            bar.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda *a: True)
    dep = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    expect("signals: GLibUnix.signal_add is used when available",
           len(calls) == 4 and all(c[0] == "signal_add" for c in calls)
           and all(c[1][0] == GLib.PRIORITY_DEFAULT for c in calls))
    expect("signals: registering four handlers through GLibUnix emits no deprecation warning", not dep)

    # This box's GLib marks signal_add non-introspectable, so only signal_add_full is exposed.
    calls.clear()
    del GLibUnix.signal_add
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        bar.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda *a: True)
    dep = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    expect("signals: GLibUnix.signal_add_full is used when signal_add is not exposed",
           len(calls) == 1 and calls[0][0] == "signal_add_full"
           and calls[0][1][:2] == (GLib.PRIORITY_DEFAULT, signal.SIGUSR1))
    expect("signals: signal_add_full emits no deprecation warning", not dep)
    for n, v in saved.items():
        if v is None:
            if hasattr(GLibUnix, n):
                delattr(GLibUnix, n)
        else:
            setattr(GLibUnix, n, v)

    # Real registration on this box, with warnings turned into errors.
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        ids = [bar.unix_signal_add(GLib.PRIORITY_DEFAULT, s, lambda *a: True)
               for s in (signal.SIGUSR1, signal.SIGUSR2, signal.SIGTERM, signal.SIGINT)]
    expect("signals: real GLibUnix registration returns source ids without warnings",
           all(isinstance(i, int) and i > 0 for i in ids))
    for i in ids:
        GLib.source_remove(i)
else:
    expect("signals: GLibUnix typelib present on this box", False)

# GLibUnix unavailable: fall back to GLib.unix_signal_add.
calls.clear()
real_require = gi.require_version
def no_glib_unix(namespace, version):
    if namespace == "GLibUnix":
        raise ValueError("Namespace GLibUnix not available")
    return real_require(namespace, version)
gi.require_version = no_glib_unix
saved_glib = GLib.unix_signal_add
GLib.unix_signal_add = recorder("glib")
try:
    bar.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda *a: True)
finally:
    GLib.unix_signal_add = saved_glib
    gi.require_version = real_require
expect("signals: falls back to GLib.unix_signal_add when GLibUnix is unavailable",
       len(calls) == 1 and calls[0][0] == "glib"
       and calls[0][1][:2] == (GLib.PRIORITY_DEFAULT, signal.SIGTERM))

sys.exit(1 if failures else 0)
PY
sig_rc=$?
while IFS= read -r line; do
  case $line in
    ok\ \ \ *) pass_ "${line#ok   }" ;;
    FAIL\ *) fail_ "${line#FAIL }" ;;
    *) [[ -z $line ]] || echo "     $line" ;;
  esac
done < "$work/signals.out"
check "signals: signal helper checks exit cleanly" '[[ $sig_rc == 0 ]]'

check "scripts: bar.sh and this test are ShellCheck-clean" \
  '/home/box/.local/bin/shellcheck -x "$bar" "$tests_directory/test-demiarch-bar-startup.sh" 2>/dev/null || shellcheck -x "$bar" "$tests_directory/test-demiarch-bar-startup.sh"'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
