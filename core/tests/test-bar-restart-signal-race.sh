#!/usr/bin/env bash
# Regression tests for the demiarch-bar update restart signal-kill race:
#   1. bar.sh start ignores USR1/USR2/HUP/RTMIN+8/9/10 across execve so matugen (SIGUSR2)
#      and updates.sh (SIGRTMIN+8) cannot kill python3 before demiarch-bar.py installs handlers,
#      while Python signal.signal() cleanly overrides SIG_IGN.
#   2. demiarch-bar.py installs early signal guards at the very top of the file (before
#      preload_gtk_layer_shell / heavy imports) when invoked with "run".
#   3. bar.sh serializes concurrent start/restart calls with flock and never leaks the lock fd
#      to the detached bar daemon.
#   4. bar.sh mirrors startup and immediate-exit diagnostics to a bounded persistent log at
#      $XDG_STATE_HOME/demiarch/bar.log and picks the newest live wayland-* socket.
#   5. desktop_refresh_live_session() waits for and verifies bar liveness even when stale_bar
#      is empty, retries once if the bar did not come back, and records failure if retry fails.
#
#   core/tests/test-bar-restart-signal-race.sh
set -uo pipefail
unset DEMIARCH_DRY_RUN DEMIARCH_DESTDIR DEMIARCH_SKIP_CONFIGS DEMIARCH_PROFILE DEMIARCH_USER \
  XDG_RUNTIME_DIR XDG_STATE_HOME HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
bar=$repo/desktops/shared/hypr/bar.sh
bar_py=$repo/desktops/shared/hypr/demiarch-bar.py

work=$(mktemp -d)
cleanup() {
  pkill -KILL -f "$work/" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# wait_for_file FILE: wait up to 10 seconds for a complete, published file.
wait_for_file() {
  local deadline=$(( SECONDS + 10 ))
  while [[ ! -s $1 ]]; do
    (( SECONDS < deadline )) || return 1
    sleep 0.02
  done
}

# ── 1. bar.sh start signal immunity across execve + Python override ──
test_bar_sh_signal_immunity() {
  local d=$work/sig_immunity
  mkdir -p "$d/bin" "$d/home/.config/hypr" "$d/run/demiarch-bar" "$d/state"
  : > "$d/home/.config/hypr/demiarch-bar.py"

  cat > "$d/bin/python3" <<MOCK
#!/usr/bin/env bash
# Simulate slow CPython startup while external matugen/updates signals arrive, then verify
# SIG_IGN was inherited and Python can override it cleanly.
echo \$\$ > "$d/child.pid.tmp"
mv "$d/child.pid.tmp" "$d/child.pid"
deadline=\$(( SECONDS + 15 ))
while [[ ! -e "$d/signals-sent" ]]; do
  (( SECONDS < deadline )) || exit 1
  sleep 0.02
done
exec "$(command -v python3)" - "$d/sig-result" <<'PY'
import os, signal, sys
out = sys.argv[1]
inherited = {
    "USR1": signal.getsignal(signal.SIGUSR1) == signal.SIG_IGN,
    "USR2": signal.getsignal(signal.SIGUSR2) == signal.SIG_IGN,
    "HUP": signal.getsignal(signal.SIGHUP) == signal.SIG_IGN,
    "RT8": signal.getsignal(signal.SIGRTMIN + 8) == signal.SIG_IGN,
    "RT9": signal.getsignal(signal.SIGRTMIN + 9) == signal.SIG_IGN,
    "RT10": signal.getsignal(signal.SIGRTMIN + 10) == signal.SIG_IGN,
}
caught = []
def h(s, _f): caught.append(s)
signal.signal(signal.SIGUSR2, h)
signal.signal(signal.SIGRTMIN + 8, h)
os.kill(os.getpid(), signal.SIGUSR2)
os.kill(os.getpid(), signal.SIGRTMIN + 8)
ok = all(inherited.values()) and (signal.SIGUSR2 in caught) and ((signal.SIGRTMIN + 8) in caught)
with open(out + ".tmp", "w", encoding="utf-8") as fh:
    fh.write("OK\n" if ok else f"FAIL {inherited} {caught}\n")
os.replace(out + ".tmp", out)
PY
MOCK
  # Do not mistake a bar running outside this test for the test's own bar.
  cat > "$d/bin/pgrep" <<MOCK
#!/bin/sh
[ -s "$d/child.pid" ] && kill -0 "\$(cat "$d/child.pid")" 2>/dev/null
MOCK
  chmod +x "$d/bin/python3" "$d/bin/pgrep"

  env HOME="$d/home" XDG_CONFIG_HOME="$d/home/.config" XDG_RUNTIME_DIR="$d/run" \
    XDG_STATE_HOME="$d/state" PATH="$d/bin:$PATH" bash "$bar" start >/dev/null 2>&1 &
  local starter=$!

  wait_for_file "$d/child.pid" || {
    echo "child pid never recorded"
    cat "$d/run/demiarch-bar/bar.log" 2>/dev/null || true
    return 1
  }
  local pid
  pid=$(cat "$d/child.pid")

  # Hammer the starting process with SIGUSR2 and SIGRTMIN+8 during its startup window.
  for _ in 1 2 3 4 5; do
    kill -USR2 "$pid" 2>/dev/null || true
    kill -RTMIN+8 "$pid" 2>/dev/null || true
    sleep 0.04
  done
  : > "$d/signals-sent"

  wait "$starter" || true
  wait_for_file "$d/sig-result" || true
  [[ $(cat "$d/sig-result" 2>/dev/null) == OK ]] || { echo "result: $(cat "$d/sig-result" 2>/dev/null)"; return 1; }
}

# ── 2. demiarch-bar.py installs early signal guards at the very top of the file ──
test_bar_py_top_level_guards() {
  local d=$work/py_top_guards
  mkdir -p "$d/rt"

  # 2a. Static ordering check: SIG_* and top-level guard precede preload/heavy imports.
  python3 - "$bar_py" <<'PY'
import sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    text = fh.read()
sig_pos = text.find("SIG_UPDATES = signal.SIGRTMIN + 8")
guard_pos = text.find('if __name__ == "__main__" and "run" in sys.argv[1:]:')
preload_pos = text.find("def preload_gtk_layer_shell(")
ctypes_pos = text.find("import ctypes")
assert sig_pos != -1 and guard_pos != -1, "SIG_UPDATES or top-level guard missing"
assert sig_pos < guard_pos, "SIG_UPDATES/SIG_MODE/SIG_APPMENU must be defined before install_early_signal_guards runs"
assert preload_pos != -1 and guard_pos < preload_pos, "early signal guard must precede preload_gtk_layer_shell"
assert ctypes_pos != -1 and guard_pos < ctypes_pos, "early signal guard must precede heavy imports"
PY

  # 2b. Real execution check: invoke python3 demiarch-bar.py run as __main__ headless,
  # send SIGUSR2 and SIGRTMIN+8 during startup, and verify no NameError/Traceback and survival.
  env -u DISPLAY -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE \
    XDG_RUNTIME_DIR="$d/rt" python3 "$bar_py" run >"$d/stdout" 2>"$d/stderr" &
  local pid=$!
  sleep 0.08
  kill -USR2 "$pid" 2>/dev/null || true
  kill -RTMIN+8 "$pid" 2>/dev/null || true
  sleep 0.12
  kill -USR2 "$pid" 2>/dev/null || true
  kill -RTMIN+8 "$pid" 2>/dev/null || true
  sleep 0.2
  local alive=0
  if kill -0 "$pid" 2>/dev/null; then
    alive=1
    kill -TERM "$pid" 2>/dev/null || true
  fi
  wait "$pid" 2>/dev/null || true

  if grep -Eq 'Traceback|NameError' "$d/stderr"; then
    echo "demiarch-bar.py run raised an exception on startup:"
    cat "$d/stderr"
    return 1
  fi
  if (( ! alive )); then
    echo "demiarch-bar.py run died during startup under SIGUSR2/SIGRTMIN+8:"
    cat "$d/stderr"
    return 1
  fi

  # 2c. Real __main__ execution via runpy with stubbed gi: assert clean exit 0 and early capture.
  python3 - "$bar_py" <<'PY'
import os, runpy, signal, sys, types

class _StopRun(SystemExit):
    pass

# Stub gi so run_bar_daemon() stops right after top-level + main() dispatch without needing GTK/display.
fake_gi = types.ModuleType("gi")
def _require_version(*_args, **_kwargs):
    # Send SIGUSR2 and SIGRTMIN+8 right here, after top-level guards installed.
    os.kill(os.getpid(), signal.SIGUSR2)
    os.kill(os.getpid(), signal.SIGRTMIN + 8)
    raise _StopRun(0)
fake_gi.require_version = _require_version
sys.modules["gi"] = fake_gi

target = sys.argv[1]
sys.argv = [target, "run"]
try:
    runpy.run_path(target, run_name="__main__")
except _StopRun as exc:
    assert exc.code == 0, f"unexpected exit code: {exc.code}"
PY
}

# ── 3. bar.sh flock serialization and non-inherited lock fd ──
test_bar_sh_flock_and_no_fd_leak() {
  local d=$work/flock_case
  mkdir -p "$d/bin" "$d/home/.config/hypr" "$d/run/demiarch-bar" "$d/state"
  : > "$d/home/.config/hypr/demiarch-bar.py"

  cat > "$d/bin/pgrep" <<MOCK
#!/bin/sh
for a in "\$@"; do last=\$a; done
case "\$last" in
  waybar) exit 1 ;;
  *demiarch-bar*) [ -s "$d/running.pid" ] && kill -0 "\$(cat "$d/running.pid")" 2>/dev/null ;;
  *) exit 1 ;;
esac
MOCK
  cat > "$d/bin/pkill" <<MOCK
#!/bin/sh
if [ -s "$d/running.pid" ]; then
  kill "\$(cat "$d/running.pid")" 2>/dev/null || true
  rm -f "$d/running.pid"
fi
exit 0
MOCK
  cat > "$d/bin/python3" <<MOCK
#!/usr/bin/env bash
echo \$\$ > "$d/running.pid"
echo \$\$ >> "$d/started.pids"
exec sleep 30
MOCK
  chmod +x "$d/bin/pgrep" "$d/bin/pkill" "$d/bin/python3"

  env HOME="$d/home" XDG_CONFIG_HOME="$d/home/.config" XDG_RUNTIME_DIR="$d/run" \
    XDG_STATE_HOME="$d/state" PATH="$d/bin:$PATH" bash "$bar" restart >/dev/null 2>&1 &
  local p1=$!
  env HOME="$d/home" XDG_CONFIG_HOME="$d/home/.config" XDG_RUNTIME_DIR="$d/run" \
    XDG_STATE_HOME="$d/state" PATH="$d/bin:$PATH" bash "$bar" restart >/dev/null 2>&1 &
  local p2=$!
  wait "$p1" "$p2" || return 1

  # Exactly one live daemon should remain, and bar.lock must be free (not leaked to the daemon).
  local live_pid
  live_pid=$(cat "$d/running.pid" 2>/dev/null || true)
  if [[ -z $live_pid ]] || ! kill -0 "$live_pid" 2>/dev/null; then echo "no live bar after concurrent restarts"; return 1; fi
  flock -n "$d/run/demiarch-bar/bar.lock" true || { echo "lock fd leaked to daemon"; kill "$live_pid" 2>/dev/null || true; return 1; }
  kill "$live_pid" 2>/dev/null || true
}

# ── 4. Persistent bounded log + immediate-exit log + newest wayland-* socket ──
test_persistent_log_and_newest_wayland() {
  local d=$work/log_case
  mkdir -p "$d/bin" "$d/home/.config/hypr" "$d/run/demiarch-bar" "$d/state/demiarch"
  : > "$d/home/.config/hypr/demiarch-bar.py"

  # Create two unix sockets with different mtimes: wayland-0 (older) and wayland-1 (newer).
  python3 -c 'import os, socket, sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()
os.utime(sys.argv[1], (1000000, 1000000))
os.utime(sys.argv[2], (2000000, 2000000))' "$d/run/wayland-0" "$d/run/wayland-1"

  # Pre-populate persistent log with 280 lines to verify bounded trimming.
  local i
  for (( i = 1; i <= 280; i++ )); do
    printf 'old-line-%d\n' "$i"
  done > "$d/state/demiarch/bar.log"

  cat > "$d/bin/pgrep" <<'MOCK'
#!/bin/sh
exit 1
MOCK
  cat > "$d/bin/python3" <<'MOCK'
#!/bin/sh
echo "simulated immediate crash" >&2
exit 42
MOCK
  chmod +x "$d/bin/pgrep" "$d/bin/python3"

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE \
    HOME="$d/home" XDG_CONFIG_HOME="$d/home/.config" XDG_RUNTIME_DIR="$d/run" \
    XDG_STATE_HOME="$d/state" PATH="$d/bin:$PATH" bash "$bar" start >/dev/null 2>&1

  local slog=$d/state/demiarch/bar.log
  local rlog=$d/run/demiarch-bar/bar.log
  local count
  count=$(wc -l < "$slog")
  (( count <= 210 )) || { echo "persistent log not trimmed: $count lines"; return 1; }
  grep -q 'WAYLAND_DISPLAY=wayland-1' "$slog" || { echo "did not pick newest wayland-1:"; tail -n 5 "$slog"; return 1; }
  grep -q 'exited immediately after start (exit=42)' "$slog" || { echo "missing immediate-exit line in state log:"; tail -n 5 "$slog"; return 1; }
  grep -q 'exited immediately after start (exit=42)' "$rlog" || { echo "missing immediate-exit line in runtime log:"; tail -n 5 "$rlog"; return 1; }
}

# ── 5. desktop_refresh_live_session() verifies bar liveness when stale_bar is empty ──
setup_refresh_env() {
  local mode=$1
  FAKE=$work/refresh_$mode
  HOME_DIR=$FAKE/home
  uid=$(id -u)
  me=$(id -un)
  RT=$FAKE/run/$uid
  mkdir -p "$HOME_DIR/.config/hypr" "$RT/hypr/sig-live" "$FAKE/bin"
  python3 -c 'import socket, sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()' \
    "$RT/bus" "$RT/wayland-1" "$RT/hypr/sig-live/.socket.sock"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$me" "$uid" "$(id -g)" "$HOME_DIR" > "$FAKE/passwd"
  printf '#!/usr/bin/env python3\nimport time\ntime.sleep(600)\n' > "$HOME_DIR/.config/hypr/demiarch-bar.py"

  cat > "$HOME_DIR/.config/hypr/bar.sh" <<STUB
#!/usr/bin/env bash
count=0
[[ -f "$FAKE/bar-calls" ]] && count=\$(cat "$FAKE/bar-calls")
count=\$(( count + 1 ))
echo "\$count" > "$FAKE/bar-calls"
# Always kill the old bar like real bar.sh restart does.
if [[ -s "$FAKE/old-bar.pid" ]]; then
  kill "\$(cat "$FAKE/old-bar.pid")" 2>/dev/null || true
  rm -f "$FAKE/old-bar.pid"
fi
if [[ "$mode" == retry_succeeds && \$count -ge 2 ]]; then
  exec python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run
fi
# First call (or always in retry_fails) dies without leaving a bar running.
exit 0
STUB
  chmod +x "$HOME_DIR/.config/hypr/bar.sh"

  cat > "$HOME_DIR/.config/hypr/config-errors.sh" <<'STUB'
#!/usr/bin/env bash
exec sleep 60
STUB
  chmod +x "$HOME_DIR/.config/hypr/config-errors.sh"

  cat > "$FAKE/bin/hyprctl" <<'STUB'
#!/usr/bin/env bash
if [[ $1 == dispatch && $2 == hl.dsp.exec_cmd\(* ]]; then
  python3 -c 'import ast, subprocess, sys
s = sys.argv[1]
cmd = ast.literal_eval(s[len("hl.dsp.exec_cmd("):-1])
subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)' "$2"
  echo ok
fi
STUB
  cat > "$FAKE/bin/getent" <<'STUB'
#!/usr/bin/env bash
[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi
STUB
  chmod +x "$FAKE/bin/hyprctl" "$FAKE/bin/getent"
  export FAKE

  # Start a FRESH bar (after files exist, so stale_bar is empty!).
  sleep 0.15
  env HOME="$HOME_DIR" XDG_RUNTIME_DIR="$RT" python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run >/dev/null 2>&1 &
  echo "$!" > "$FAKE/old-bar.pid"
  sleep 0.2
}

run_refresh() {
  # shellcheck disable=SC2016
  env -u XDG_RUNTIME_DIR PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" USER="$me" \
    DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR= DEMIARCH_USER="$me" DEMIARCH_PROFILE=floating \
    DEMIARCH_RUN_USER_ROOT="$FAKE/run" NO_COLOR=1 FAKE="$FAKE" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_refresh_live_session' \
    > "$FAKE/out" 2>&1 < /dev/null
}

test_refresh_retries_bar_when_not_stale() {
  setup_refresh_env retry_succeeds
  run_refresh || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$FAKE/bar-calls" 2>/dev/null) == 2 ]] || { echo "expected 2 bar.sh restart calls, got: $(cat "$FAKE/bar-calls" 2>/dev/null)"; cat "$FAKE/out"; return 1; }
  pgrep -f -u "$uid" "$HOME_DIR/.config/hypr/demiarch-bar\.py run" >/dev/null 2>&1 || { echo "bar not running after retry"; cat "$FAKE/out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "unexpected failed marker"; cat "$RT/demiarch-daemon-restart-failed"; return 1; }
}

test_refresh_records_failure_when_retry_also_fails() {
  setup_refresh_env retry_fails
  run_refresh || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$FAKE/bar-calls" 2>/dev/null) == 2 ]] || { echo "expected 2 bar.sh restart calls, got: $(cat "$FAKE/bar-calls" 2>/dev/null)"; cat "$FAKE/out"; return 1; }
  grep -qx 'bar' "$RT/demiarch-daemon-restart-failed" || { echo "missing bar in failed marker"; cat "$FAKE/out"; return 1; }
  grep -q 'did not come back after restart' "$FAKE/out" || { echo "missing warning"; cat "$FAKE/out"; return 1; }
}

check "bar.sh start: USR2 and RTMIN+8 during startup never kill bar, and Python overrides SIG_IGN" \
  test_bar_sh_signal_immunity
check "demiarch-bar.py: early signal guards run at top of file before preload/heavy imports" \
  test_bar_py_top_level_guards
check "bar.sh: concurrent restarts serialize via flock and do not leak lock fd to daemon" \
  test_bar_sh_flock_and_no_fd_leak
check "bar.sh: persistent state log is bounded, records immediate exit, and picks newest wayland socket" \
  test_persistent_log_and_newest_wayland
check "desktop_refresh_live_session: waits for bar and retries once even when stale_bar is empty" \
  test_refresh_retries_bar_when_not_stale
check "desktop_refresh_live_session: records bar in failed marker when retry also fails (stale_bar empty)" \
  test_refresh_records_failure_when_retry_also_fails

echo "$passed passed, $failed failed"
(( failed == 0 ))
