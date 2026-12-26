#!/usr/bin/env bash
# Checks that demiarch update reloads resident session daemons whose code changed, and asks
# for a log out and back in when a session process still runs old code. No root, no network,
# no real Hyprland: a fake account home and runtime directory live in a temporary folder,
# hyprctl is a stub that starts dispatched commands the way Hyprland does, and the daemons
# are small scripts with the same command lines as the real ones.
#
#   core/tests/test-session-daemons.sh
set -uo pipefail
unset DEMIARCH_DRY_RUN DEMIARCH_DESTDIR DEMIARCH_SKIP_CONFIGS DEMIARCH_PROFILE DEMIARCH_USER \
  XDG_RUNTIME_DIR HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
pids_file=$work/pids
: > "$pids_file"
cleanup() {
  local p
  for p in $(cat "$pids_file" 2>/dev/null); do kill -KILL "$p" 2>/dev/null || true; done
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

uid=$(id -u)
me=$(id -un)

setup() {
  local p s
  for p in $(cat "$pids_file"); do kill -KILL "$p" 2>/dev/null || true; done
  pkill -KILL -f "$work/" 2>/dev/null || true
  : > "$pids_file"
  FAKE=$work/case.$RANDOM$RANDOM
  HOME_DIR=$FAKE/home
  RT=$FAKE/run/$uid
  mkdir -p "$HOME_DIR/.config/hypr" "$HOME_DIR/.config/waybar" "$HOME_DIR/.config/swaync" \
    "$RT/hypr/sig-live" "$FAKE/bin" "$FAKE/root/var/lib/pacman/local" "$FAKE/root/usr/lib/modules" "$FAKE/root/usr/lib/modules/$(uname -r)"
  python3 -c 'import socket,sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()' \
    "$RT/bus" "$RT/wayland-1" "$RT/hypr/sig-live/.socket.sock"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$me" "$uid" "$(id -g)" "$HOME_DIR" > "$FAKE/passwd"

  printf '#!/usr/bin/env python3\nimport time\ntime.sleep(600)\n' > "$FAKE/pysleep.py"
  for s in hypr/demiarch_menu.py hypr/app-launcher.py hypr/rofi-backdrop.py hypr/displays.py hypr/demiarch-bar.py; do
    cp "$FAKE/pysleep.py" "$HOME_DIR/.config/$s"
  done
  for s in hypr/launcher.sh hypr/rofi-backdrop.sh hypr/display.sh hypr/bar.sh; do
    cat > "$HOME_DIR/.config/$s" <<STUB
#!/usr/bin/env bash
echo "$s \$*" >> "$FAKE/starts"
case "\$1 \${2:-}" in
  "--daemon ") exec python3 "$HOME_DIR/.config/hypr/app-launcher.py" --daemon ;;
  "restart "|"start ") exec python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run ;;
  "hotplug watch") exec python3 "$HOME_DIR/.config/hypr/displays.py" watch ;;
  *) exec python3 "$HOME_DIR/.config/hypr/rofi-backdrop.py" ;;
esac
STUB
    chmod +x "$HOME_DIR/.config/$s"
  done
  cat > "$HOME_DIR/.config/hypr/config-errors.sh" <<STUB
#!/usr/bin/env bash
echo "config-errors \$*" >> "$FAKE/starts"
echo "\$\$" >> "$FAKE/watch-pids"
exec sleep 600
STUB
  chmod +x "$HOME_DIR/.config/hypr/config-errors.sh"
  cat > "$HOME_DIR/.config/hypr/demiarch_menu.py" <<STUB
#!/usr/bin/env python3
import time
open("$FAKE/starts", "a").write("demiarch_menu.py daemon\n")
time.sleep(600)
STUB
  : > "$HOME_DIR/.config/hypr/demiarch_gtk.py"
  printf '#!/usr/bin/env python3\nimport time\ntime.sleep(600)\n' > "$HOME_DIR/.config/waybar/appmenu.py"
  cp "$HOME_DIR/.config/waybar/appmenu.py" "$HOME_DIR/.config/hypr/windowpos.py"
  chmod +x "$HOME_DIR/.config/waybar/appmenu.py" "$HOME_DIR/.config/hypr/windowpos.py"
  : > "$HOME_DIR/.config/hypr/autostart.lua"
  : > "$HOME_DIR/.config/hypr/mode-common.lua"
  : > "$HOME_DIR/.config/swaync/config.json"

  cat > "$FAKE/bin/hyprctl" <<'STUB'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$FAKE/hyprctl-calls"
if [[ $1 == dispatch && $2 == hl.dsp.exec_cmd\(* ]]; then
  [[ -z ${HYPRCTL_DISPATCH_FAIL:-} ]] || { echo error; exit 1; }
  python3 -c 'import ast, subprocess, sys
s = sys.argv[1]
cmd = ast.literal_eval(s[len("hl.dsp.exec_cmd("):-1])
subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)' "$2"
  echo ok
fi
STUB
  chmod +x "$FAKE/bin/hyprctl"
  cat > "$FAKE/bin/getent" <<'STUB'
#!/usr/bin/env bash
[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi
STUB
  chmod +x "$FAKE/bin/getent"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$FAKE/bin/pacman"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$FAKE/bin/sudo"
  chmod +x "$FAKE/bin/pacman" "$FAKE/bin/sudo"
  export FAKE
}

start_as() {
  env HOME="$HOME_DIR" XDG_RUNTIME_DIR="$RT" "$@" >/dev/null 2>&1 &
  echo "$!" >> "$pids_file"
  LAST_PID=$!
}

start_daemons() {
  start_as python3 "$HOME_DIR/.config/hypr/demiarch_menu.py" daemon; MENU_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/app-launcher.py" --daemon; LAUNCHER_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/waybar/appmenu.py" daemon; APPMENU_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/rofi-backdrop.py"; BACKDROP_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/displays.py" watch; DISPLAYS_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/windowpos.py"; WINDOWPOS_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run
  start_as bash "$HOME_DIR/.config/hypr/config-errors.sh" watch
  start_as bash -c 'exec -a Hyprland sleep 600'; HYPR_PID=$LAST_PID
  sleep 0.3
}

alive() { [[ -d /proc/$1 ]] && ! grep -q '^State:.*Z' "/proc/$1/status" 2>/dev/null; }

refresh() {
  env -u XDG_RUNTIME_DIR PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" USER="$me" \
    DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR= DEMIARCH_USER="$me" DEMIARCH_PROFILE=floating \
    DEMIARCH_RUN_USER_ROOT="$FAKE/run" NO_COLOR=1 FAKE="$FAKE" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_refresh_live_session' \
    > "$FAKE/out" 2>&1 < /dev/null
}

reasons() {
  env PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$FAKE/root" \
    bash -c 'source "$DEMIARCH_ROOT/lib/session-daemons.sh"; session_stale_reasons "$1" "$2" "$3" "$4"' \
    _ "$uid" "$HOME_DIR" "$RT" "$HYPR_PID"
}

prompt() {
  local rc=0
  env -u XDG_RUNTIME_DIR -u HYPRLAND_INSTANCE_SIGNATURE -u WAYLAND_DISPLAY \
    PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" USER="$me" \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" DEMIARCH_RUN_USER_ROOT="$FAKE/run" \
    DEMIARCH_USER="$me" NO_COLOR=1 FAKE="$FAKE" \
    "$repo/bin/demiarch" update --no-sync --no-converge --yes > "$FAKE/prompt-out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}

dispatched() { grep -c 'hl.dsp.exec_cmd' "$FAKE/hyprctl-calls" 2>/dev/null || true; }

wait_gone() {
  local i
  for (( i = 0; i < 50; i++ )); do alive "$1" || return 0; sleep 0.1; done
  return 1
}

start_time_orders_writes() {
  # shellcheck source=core/lib/session-daemons.sh
  source "$repo/lib/session-daemons.sh"
  local d i s p
  d=$(mktemp -d "$work/time.XXXX")
  for (( i = 0; i < 8; i++ )); do
    touch "$d/before"
    sleep 0.05 &
    s=$(session_proc_start "$!")
    wait
    if session_files_changed_after "$s" "$d/before"; then echo "process started after the write looks stale"; return 1; fi
    sleep 600 &
    p=$!
    sleep 0.2
    touch "$d/after"
    s=$(session_proc_start "$p")
    kill "$p"
    if ! session_files_changed_after "$s" "$d/after"; then echo "process started before the write looks fresh"; return 1; fi
  done
}

stale_daemons_restarted_through_hyprland() {
  setup; start_daemons
  sleep 0.2
  touch "$HOME_DIR/.config/hypr/demiarch_menu.py" "$HOME_DIR/.config/hypr/app-launcher.py" \
    "$HOME_DIR/.config/waybar/appmenu.py" "$HOME_DIR/.config/hypr/rofi-backdrop.py" \
    "$HOME_DIR/.config/hypr/displays.py" "$HOME_DIR/.config/hypr/windowpos.py"
  refresh || { cat "$FAKE/out"; return 1; }
  local pid name
  for pid in "$MENU_PID" "$LAUNCHER_PID" "$APPMENU_PID" "$BACKDROP_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    wait_gone "$pid" || { echo "stale pid $pid still running"; cat "$FAKE/out"; return 1; }
  done
  for name in 'demiarch_menu\.py daemon' 'launcher\.sh --daemon' 'appmenu\.py daemon' \
    'rofi-backdrop\.sh' 'display\.sh hotplug watch' 'windowpos\.py'; do
    grep -q "hl.dsp.exec_cmd(.*$name" "$FAKE/hyprctl-calls" || { echo "not started through Hyprland: $name"; cat "$FAKE/hyprctl-calls" "$FAKE/out"; return 1; }
  done
  grep -q 'restarted the menu daemon with the updated code' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  grep -q 'restarted the app launcher daemon with the updated code' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "marker left behind"; cat "$RT/demiarch-daemon-restart-failed"; return 1; }
  sleep 0.3
  [[ -z $(reasons) ]] || { echo "still stale after restart:"; reasons; return 1; }
}

fresh_daemons_left_alone() {
  setup
  touch "$HOME_DIR/.config/hypr/demiarch_menu.py" "$HOME_DIR/.config/hypr/app-launcher.py" \
    "$HOME_DIR/.config/waybar/appmenu.py" "$HOME_DIR/.config/hypr/rofi-backdrop.py" \
    "$HOME_DIR/.config/hypr/displays.py" "$HOME_DIR/.config/hypr/windowpos.py"
  sleep 0.2
  start_daemons
  refresh || { cat "$FAKE/out"; return 1; }
  sleep 0.3
  local pid
  for pid in "$MENU_PID" "$LAUNCHER_PID" "$APPMENU_PID" "$BACKDROP_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    alive "$pid" || { echo "fresh pid $pid was stopped"; cat "$FAKE/out" "$FAKE/hyprctl-calls"; return 1; }
  done
  ! grep -q 'restarted the' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  [[ $(dispatched) == 2 ]] || { cat "$FAKE/hyprctl-calls"; return 1; }
}

failed_restart_is_recorded() {
  setup; start_daemons
  sleep 0.2
  touch "$HOME_DIR/.config/hypr/demiarch_menu.py"
  HYPRCTL_DISPATCH_FAIL=1 refresh || { cat "$FAKE/out"; return 1; }
  wait_gone "$MENU_PID" || { echo "stale menu daemon not stopped"; return 1; }
  grep -qx 'menu daemon' "$RT/demiarch-daemon-restart-failed" || { echo "no marker"; cat "$FAKE/out"; return 1; }
  reasons > "$FAKE/reasons"; grep -q 'the menu daemon was stopped for a restart and is not running the updated code' "$FAKE/reasons"
}

prompt_stale_daemon_asks_for_relog() {
  setup; start_daemons
  sleep 0.2
  touch "$HOME_DIR/.config/hypr/demiarch_menu.py" "$HOME_DIR/.config/hypr/demiarch_gtk.py"
  reasons > "$FAKE/reasons"; grep -q 'the menu daemon is still running the code from before this update' "$FAKE/reasons" || { reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'menu daemon is still running' "$FAKE/prompt-out"
}

prompt_restarted_daemons_do_not_ask_for_relog() {
  setup; start_daemons
  sleep 0.2
  touch "$HOME_DIR/.config/hypr/demiarch_menu.py" "$HOME_DIR/.config/hypr/app-launcher.py"
  refresh || { cat "$FAKE/out"; return 1; }
  sleep 0.3
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  ! grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'no restart or log out needed' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
}

prompt_autostart_change_asks_for_relog() {
  setup; start_daemons
  sleep 0.2
  touch "$HOME_DIR/.config/hypr/autostart.lua"
  reasons > "$FAKE/reasons"; grep -q '^autostart.lua changed' "$FAKE/reasons" || { reasons; return 1; }
  touch "$HOME_DIR/.config/hypr/mode-common.lua"
  reasons > "$FAKE/reasons"; grep -q '^mode-common.lua changed' "$FAKE/reasons" || { reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
}

prompt_third_party_change_asks_for_relog() {
  setup; start_daemons
  start_as bash -c 'exec -a swaync sleep 600'
  start_as bash -c 'exec -a hypridle sleep 600'
  sleep 0.3
  [[ -z $(reasons) ]] || { echo "unexpected:"; reasons; return 1; }
  touch "$HOME_DIR/.config/swaync/config.json"
  reasons > "$FAKE/reasons"; grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "swaync config"; reasons; return 1; }
  mkdir -p "$FAKE/root/var/lib/pacman/local/hypridle-0.1.7-1"
  printf '%%NAME%%\nhypridle\n\n%%INSTALLDATE%%\n%s\n' "$(( $(date +%s) + 5 ))" > "$FAKE/root/var/lib/pacman/local/hypridle-0.1.7-1/desc"
  reasons > "$FAKE/reasons"; grep -q 'hypridle was updated; the running hypridle is still the old one' "$FAKE/reasons" || { echo "hypridle package"; reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
}

prompt_marker_asks_for_relog() {
  setup; start_daemons
  echo 'app launcher daemon' > "$RT/demiarch-daemon-restart-failed"
  [[ -z $(reasons) ]] || { reasons; return 1; }
  kill "$LAUNCHER_PID"; wait_gone "$LAUNCHER_PID"
  reasons > "$FAKE/reasons"; grep -q 'the app launcher daemon was stopped for a restart and is not running the updated code' "$FAKE/reasons" || { reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "marker not cleared"; return 1; }
}

check "start time: a daemon started right after a file write is not stale, one started before it is" \
  start_time_orders_writes
check "live refresh: stale resident daemons are stopped and restarted through Hyprland" \
  stale_daemons_restarted_through_hyprland
check "live refresh: fresh resident daemons are not restarted" \
  fresh_daemons_left_alone
check "live refresh: a restart that fails is recorded for the update prompt" \
  failed_restart_is_recorded
check "update prompt: a daemon still running old code asks for a log out and back in" \
  prompt_stale_daemon_asks_for_relog
check "update prompt: daemons restarted in place do not ask for a log out and back in" \
  prompt_restarted_daemons_do_not_ask_for_relog
check "update prompt: a changed autostart.lua or mode-common.lua asks for a log out and back in" \
  prompt_autostart_change_asks_for_relog
check "update prompt: a changed third-party daemon config or package asks for a log out and back in" \
  prompt_third_party_change_asks_for_relog
check "update prompt: a daemon stopped for a restart that did not come back asks for a log out and back in" \
  prompt_marker_asks_for_relog

echo "$passed passed, $failed failed"
(( failed == 0 ))
