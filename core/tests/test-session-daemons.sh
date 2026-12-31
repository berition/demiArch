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
  kill_fake_home_procs "$work"
  rm -rf "$work"
}

# kill_fake_home_procs DIR: stop processes whose HOME or XDG_RUNTIME_DIR is inside DIR. Daemons
# started through the hyprctl stub (such as notification-clearance.py watch, #384) and the
# "sleep 600" stand-ins do not have DIR on their command line, so match their environment.
kill_fake_home_procs() {
  local dir=$1 p env
  for p in $(ps -u "$(id -u)" -o pid= 2>/dev/null); do
    [[ $p == "$$" || ! -r /proc/$p/environ ]] && continue
    env=$(tr '\0' '\n' < "/proc/$p/environ" 2>/dev/null | grep -E '^(HOME|XDG_RUNTIME_DIR)=' || true)
    if grep -qF "$dir/" <<< "$env" || grep -qxF "HOME=$dir" <<< "$env"; then
      kill -KILL "$p" 2>/dev/null || true
    fi
  done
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
  kill_fake_home_procs "$work"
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
  for s in hypr/demiarch_menu.py hypr/app-launcher.py hypr/displays.py hypr/demiarch-bar.py; do
    cp "$FAKE/pysleep.py" "$HOME_DIR/.config/$s"
  done
  for s in hypr/launcher.sh hypr/display.sh hypr/bar.sh; do
    cat > "$HOME_DIR/.config/$s" <<STUB
#!/usr/bin/env bash
echo "$s \$*" >> "$FAKE/starts"
case "\$1 \${2:-}" in
  "--daemon ") exec python3 "$HOME_DIR/.config/hypr/app-launcher.py" --daemon ;;
  "restart "|"start ") exec python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run ;;
  "hotplug watch") exec python3 "$HOME_DIR/.config/hypr/displays.py" watch ;;
  *) exit 0 ;;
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
  start_as python3 "$HOME_DIR/.config/hypr/displays.py" watch; DISPLAYS_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/windowpos.py"; WINDOWPOS_PID=$LAST_PID
  start_as python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run; BAR_PID=$LAST_PID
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
    "$HOME_DIR/.config/waybar/appmenu.py" \
    "$HOME_DIR/.config/hypr/displays.py" "$HOME_DIR/.config/hypr/windowpos.py"
  refresh || { cat "$FAKE/out"; return 1; }
  local pid name
  for pid in "$MENU_PID" "$LAUNCHER_PID" "$APPMENU_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    wait_gone "$pid" || { echo "stale pid $pid still running"; cat "$FAKE/out"; return 1; }
  done
  for name in 'demiarch_menu\.py daemon' 'launcher\.sh --daemon' 'appmenu\.py daemon' \
'display\.sh hotplug watch' 'windowpos\.py'; do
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
    "$HOME_DIR/.config/waybar/appmenu.py" \
    "$HOME_DIR/.config/hypr/displays.py" "$HOME_DIR/.config/hypr/windowpos.py"
  sleep 0.2
  start_daemons
  refresh || { cat "$FAKE/out"; return 1; }
  sleep 0.3
  local pid
  for pid in "$MENU_PID" "$LAUNCHER_PID" "$APPMENU_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    alive "$pid" || { echo "fresh pid $pid was stopped"; cat "$FAKE/out" "$FAKE/hyprctl-calls"; return 1; }
  done
  ! grep -q 'restarted the' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  # The only dispatches are the usual bar restart and the watcher starts: the config error
  # watcher, the notification clearance watcher (#384) and the sound output watcher (#605).
  # Each watcher exits on its single-instance lock when it is already running.
  local expected='bar\.sh restart|config-errors\.sh watch|notification-clearance\.py watch|sound\.sh watch'
  [[ $(dispatched) == 4 ]] || { echo "expected 4 dispatches, got $(dispatched)"; cat "$FAKE/hyprctl-calls"; return 1; }
  if grep 'hl.dsp.exec_cmd' "$FAKE/hyprctl-calls" | grep -qvE "$expected"; then
    echo "unexpected dispatch:"; cat "$FAKE/hyprctl-calls"; return 1
  fi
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
  printf -- '-- updated autostart\n' >> "$HOME_DIR/.config/hypr/autostart.lua"
  reasons > "$FAKE/reasons"; grep -q '^autostart.lua changed' "$FAKE/reasons" || { reasons; return 1; }
  # A comment in mode-common.lua is read again on reload and does not need a new login.
  printf -- '-- updated mode-common\n' >> "$HOME_DIR/.config/hypr/mode-common.lua"
  reasons > "$FAKE/reasons"; ! grep -q 'mode-common.lua' "$FAKE/reasons" || { reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
}

prompt_third_party_change_asks_for_relog() {
  setup; start_daemons
  start_as bash -c 'exec -a swaync sleep 600'
  start_as bash -c 'exec -a hypridle sleep 600'
  sleep 0.3
  [[ -z $(reasons) ]] || { echo "unexpected:"; reasons; return 1; }
  printf '{"updated": true}\n' > "$HOME_DIR/.config/swaync/config.json"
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

setup_tarball_toolbox() {
  setup
  TOOLBOX=$FAKE/toolbox
  mkdir -p "$TOOLBOX/desktops/shared/hypr" "$TOOLBOX/desktops/shared/waybar" "$TOOLBOX/desktops/shared/swaync"
  ln -s "$repo/lib" "$TOOLBOX/lib"
  local f
  for f in hypr/demiarch_menu.py hypr/app-launcher.py hypr/demiarch_gtk.py hypr/launcher.sh       hypr/displays.py hypr/display.sh       hypr/windowpos.py hypr/demiarch-bar.py hypr/bar.sh hypr/config-errors.sh       hypr/autostart.lua hypr/mode-common.lua hypr/hypridle.conf       waybar/appmenu.py swaync/config.json; do
    if [[ -e $HOME_DIR/.config/$f ]]; then
      mv "$HOME_DIR/.config/$f" "$TOOLBOX/desktops/shared/$f"
    else
      : > "$TOOLBOX/desktops/shared/$f"
    fi
    ln -s "$TOOLBOX/desktops/shared/$f" "$HOME_DIR/.config/$f"
  done
}

swap_tarball_toolbox() {
  local work_new=$FAKE/toolbox.new.$RANDOM
  mkdir -p "$work_new"
  cp -a "$TOOLBOX/desktops" "$work_new/desktops"
  ln -s "$repo/lib" "$work_new/lib"
  # Give every copied file a fresh ctime and mtime (just like tar extraction in sync_tarball).
  find "$work_new/desktops" -type f -exec touch {} +
  rm -rf "$TOOLBOX.previous"
  mv "$TOOLBOX" "$TOOLBOX.previous"
  mv "$work_new" "$TOOLBOX"
}

refresh_with_toolbox() {
  env -u XDG_RUNTIME_DIR PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" USER="$me"     DEMIARCH_ROOT="$TOOLBOX" DEMIARCH_DESTDIR= DEMIARCH_USER="$me" DEMIARCH_PROFILE=floating     DEMIARCH_RUN_USER_ROOT="$FAKE/run" NO_COLOR=1 FAKE="$FAKE"     bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_refresh_live_session'     > "$FAKE/out" 2>&1 < /dev/null
}

reasons_with_toolbox() {
  env PATH="$FAKE/bin:$PATH" HOME="$HOME_DIR" DEMIARCH_ROOT="$TOOLBOX" DEMIARCH_DESTDIR="$FAKE/root"     bash -c 'source "$DEMIARCH_ROOT/lib/session-daemons.sh"; session_stale_reasons "$1" "$2" "$3" "$4"'     _ "$uid" "$HOME_DIR" "$RT" "$HYPR_PID"
}

tarball_swap_unchanged_not_stale() {
  setup_tarball_toolbox
  start_daemons
  start_as bash -c 'exec -a swaync sleep 600'
  start_as bash -c 'exec -a hypridle sleep 600'
  sleep 0.2
  # First-run tarball swap with no manifest yet: every symlinked file gets a fresh ctime/mtime.
  swap_tarball_toolbox
  refresh_with_toolbox || { cat "$FAKE/out"; return 1; }
  local pid
  for pid in "$MENU_PID" "$LAUNCHER_PID" "$APPMENU_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    alive "$pid" || { echo "unchanged daemon $pid was restarted after tarball swap"; cat "$FAKE/out"; return 1; }
  done
  ! grep -q 'restarted the' "$FAKE/out" || { echo "unexpected restart:"; cat "$FAKE/out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "unexpected marker"; cat "$RT/demiarch-daemon-restart-failed"; return 1; }
  local r
  r=$(reasons_with_toolbox)
  [[ -z $r ]] || { echo "unexpected relog reasons after unchanged tarball swap:"; printf '%s\n' "$r"; return 1; }
}

tarball_swap_one_file_changed() {
  setup_tarball_toolbox
  start_daemons
  start_as bash -c 'exec -a swaync sleep 600'
  start_as bash -c 'exec -a hypridle sleep 600'
  sleep 0.2
  swap_tarball_toolbox
  printf '# changed menu daemon\n' >> "$TOOLBOX/desktops/shared/hypr/demiarch_menu.py"
  printf -- '-- changed autostart\n' >> "$TOOLBOX/desktops/shared/hypr/autostart.lua"
  refresh_with_toolbox || { cat "$FAKE/out"; return 1; }
  wait_gone "$MENU_PID" || { echo "changed menu daemon was not restarted"; cat "$FAKE/out"; return 1; }
  local pid
  for pid in "$LAUNCHER_PID" "$APPMENU_PID" "$DISPLAYS_PID" "$WINDOWPOS_PID"; do
    alive "$pid" || { echo "unchanged daemon $pid was restarted"; cat "$FAKE/out"; return 1; }
  done
  grep -q 'restarted the menu daemon with the updated code' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  ! grep -q 'restarted the app launcher daemon' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  local r
  r=$(reasons_with_toolbox)
  grep -q '^autostart.lua changed' <<< "$r" || { echo "missing autostart.lua reason:"; printf '%s\n' "$r"; return 1; }
  ! grep -q 'mode-common.lua' <<< "$r" || { echo "false positive mode-common.lua:"; printf '%s\n' "$r"; return 1; }
  ! grep -q 'swaync' <<< "$r" || { echo "false positive swaync:"; printf '%s\n' "$r"; return 1; }
  ! grep -q 'hypridle' <<< "$r" || { echo "false positive hypridle:"; printf '%s\n' "$r"; return 1; }
}

tarball_swap_multi_update_persists_relog() {
  setup_tarball_toolbox
  start_daemons
  sleep 0.2
  # Update 1 changes autostart.lua; user does not log out.
  swap_tarball_toolbox
  printf -- '-- update 1\n' >> "$TOOLBOX/desktops/shared/hypr/autostart.lua"
  local r1 r2
  r1=$(reasons_with_toolbox)
  grep -q '^autostart.lua changed' <<< "$r1" || { echo "update 1 missed autostart.lua:"; printf '%s\n' "$r1"; return 1; }
  # Update 2 swaps tarball again with no further change to autostart.lua.
  sleep 0.2
  swap_tarball_toolbox
  r2=$(reasons_with_toolbox)
  grep -q '^autostart.lua changed' <<< "$r2" || { echo "update 2 lost autostart.lua relog reason:"; printf '%s\n' "$r2"; return 1; }
}

config_errors_watch_sigterm_releases_lock_and_restarts() {
  setup
  # Start a real listening Unix socket for .socket2.sock so config-errors.sh watch's coproc connects.
  python3 -c '
import os, socket, sys, time
p = sys.argv[1]
try: os.unlink(p)
except FileNotFoundError: pass
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(p)
s.listen(5)
conns = []
s.settimeout(0.2)
end = time.time() + 30
while time.time() < end:
    try:
        c, _ = s.accept()
        conns.append(c)
    except socket.timeout:
        pass
' "$RT/hypr/sig-live/.socket2.sock" >/dev/null 2>&1 &
  local sock_srv=$!
  echo "$sock_srv" >> "$pids_file"
  local i
  for (( i = 0; i < 30; i++ )); do [[ -S $RT/hypr/sig-live/.socket2.sock ]] && break; sleep 0.05; done

  cp "$repo/desktops/shared/hypr/config-errors.sh" "$HOME_DIR/.config/hypr/config-errors.sh"
  chmod +x "$HOME_DIR/.config/hypr/config-errors.sh"

  # 1. Start the real watcher and verify SIGTERM kills both watcher and its python3 reader and frees fd 9.
  start_as bash "$HOME_DIR/.config/hypr/config-errors.sh" watch
  local wpid=$LAST_PID reader_pid='' lock="$RT/demiarch-config-errors.$uid.lock"
  for (( i = 0; i < 40; i++ )); do
    reader_pid=$(pgrep -P "$wpid" 2>/dev/null | head -n 1 || true)
    [[ -n $reader_pid && -e $lock ]] && break
    sleep 0.05
  done
  [[ -n $reader_pid ]] || { echo "watcher did not spawn event reader"; return 1; }
  ! flock -n "$lock" true 2>/dev/null || { echo "watcher did not hold lock"; return 1; }

  kill -TERM "$wpid"
  wait_gone "$wpid" || { echo "watcher did not exit on SIGTERM"; return 1; }
  wait_gone "$reader_pid" || { echo "event reader $reader_pid survived SIGTERM"; return 1; }
  flock -n "$lock" true 2>/dev/null || { echo "lock still held after SIGTERM"; return 1; }

  # 2. Now start a fresh watcher, modify config-errors.sh bytes, and verify live refresh restarts it cleanly.
  start_as bash "$HOME_DIR/.config/hypr/config-errors.sh" watch
  local old_wpid=$LAST_PID
  for (( i = 0; i < 40; i++ )); do
    [[ -n $(pgrep -P "$old_wpid" 2>/dev/null || true) ]] && break
    sleep 0.05
  done
  sleep 0.2
  printf '# updated watcher\n' >> "$HOME_DIR/.config/hypr/config-errors.sh"
  refresh || { cat "$FAKE/out"; return 1; }
  wait_gone "$old_wpid" || { echo "stale watcher $old_wpid still running"; cat "$FAKE/out"; return 1; }
  grep -q 'restarted the config error watcher with the updated code' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "watcher landed in failed marker"; cat "$RT/demiarch-daemon-restart-failed"; return 1; }
  sleep 0.2
  local r
  r=$(reasons)
  ! grep -q 'config error watcher' <<< "$r" || { echo "watcher still reported stale:"; printf '%s\n' "$r"; return 1; }
}

bar_restart_flow_succeeds_without_marker() {
  setup
  # Use a realistic bar.sh stub that mimics bar.sh restart: stops the old demiarch-bar.py run
  # (with a short shutdown delay) and relaunches via setsid env python3 .../demiarch-bar.py run.
  cat > "$HOME_DIR/.config/hypr/bar.sh" <<STUB
#!/usr/bin/env bash
set -euo pipefail
echo "bar.sh \$*" >> "$FAKE/starts"
if [[ \${1:-} == restart ]]; then
  pkill -TERM -f "$HOME_DIR/.config/hypr/demiarch-bar.py run" 2>/dev/null || true
  sleep 0.3
  setsid env HOME="$HOME_DIR" XDG_RUNTIME_DIR="$RT" GDK_BACKEND=wayland \
    python3 "$HOME_DIR/.config/hypr/demiarch-bar.py" run </dev/null >/dev/null 2>&1 &
fi
STUB
  chmod +x "$HOME_DIR/.config/hypr/bar.sh"
  start_daemons
  local old_bar=$BAR_PID
  sleep 0.2
  printf '# updated bar\n' >> "$HOME_DIR/.config/hypr/demiarch-bar.py"
  refresh || { cat "$FAKE/out"; return 1; }
  wait_gone "$old_bar" || { echo "old bar $old_bar still running"; cat "$FAKE/out"; return 1; }
  grep -q 'restarted the bar with the updated code' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  [[ ! -e $RT/demiarch-daemon-restart-failed ]] || { echo "bar landed in failed marker"; cat "$RT/demiarch-daemon-restart-failed"; return 1; }
  sleep 0.2
  local r
  r=$(reasons)
  [[ -z $r ]] || { echo "unexpected reasons after bar restart:"; printf '%s\n' "$r"; return 1; }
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
check "update prompt: a changed autostart.lua asks for a log out and back in" \
  prompt_autostart_change_asks_for_relog
check "update prompt: a changed third-party daemon config or package asks for a log out and back in" \
  prompt_third_party_change_asks_for_relog
check "update prompt: a daemon stopped for a restart that did not come back asks for a log out and back in" \
  prompt_marker_asks_for_relog

check "tarball swap: unchanged files with fresh ctime/mtime do not trigger restarts or relog" \
  tarball_swap_unchanged_not_stale
check "tarball swap: only files whose bytes actually changed trigger restarts or relog" \
  tarball_swap_one_file_changed
check "tarball swap: an earlier autostart.lua change stays flagged across a later unchanged swap" \
  tarball_swap_multi_update_persists_relog
check "config-errors.sh watch: SIGTERM stops watcher and reader, releases lock, and stale restart succeeds" \
  config_errors_watch_sigterm_releases_lock_and_restarts
check "bar restart: stale bar restarted through bar.sh comes back fresh without failed marker" \
  bar_restart_flow_succeeds_without_marker


swaync_colors_change_does_not_ask_for_relog() {
  setup; start_daemons
  start_as bash -c 'exec -a swaync sleep 600'
  sleep 0.3
  printf '@define-color bg #111111;\n' > "$HOME_DIR/.config/swaync/colors.css"
  reasons > "$FAKE/reasons"
  ! grep -q 'swaync' "$FAKE/reasons" || { echo "colors.css flagged swaync:"; cat "$FAKE/reasons"; return 1; }
  printf '@define-color bg #222222;\n' > "$HOME_DIR/.config/swaync/colors.css"
  refresh || { cat "$FAKE/out"; return 1; }
  reasons > "$FAKE/reasons"
  ! grep -q 'swaync' "$FAKE/reasons" || { echo "colors.css flagged swaync after refresh:"; cat "$FAKE/reasons"; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  ! grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
}

swaync_client_stub() {
  cat > "$FAKE/bin/swaync-client" <<STUB
#!/usr/bin/env bash
printf 'swaync-client %s\\n' "\$*" >> "$FAKE/swaync-client-calls"
exit \${SWAYNC_CLIENT_RC:-0}
STUB
  chmod +x "$FAKE/bin/swaync-client"
}

swaync_settings_change_reloads_in_place() {
  local f
  for f in config.json style.css; do
    setup; start_daemons
    swaync_client_stub
    printf '{}\n' > "$HOME_DIR/.config/swaync/config.json"
    printf '/* style */\\n' > "$HOME_DIR/.config/swaync/style.css"
    start_as bash -c 'exec -a swaync sleep 600'; local swaync_pid=$LAST_PID
    sleep 0.3
    [[ -z $(reasons) ]] || { echo "unexpected before change:"; reasons; return 1; }
    if [[ $f == config.json ]]; then
      printf '{"changed": "%s"}\n' "$f" > "$HOME_DIR/.config/swaync/$f"
    else
      printf '/* changed %s */\\n' "$f" >> "$HOME_DIR/.config/swaync/$f"
    fi
    reasons > "$FAKE/reasons"
    grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "$f change not seen before reload:"; reasons; return 1; }
    refresh || { cat "$FAKE/out"; return 1; }
    grep -qx 'swaync-client -R -rs' "$FAKE/swaync-client-calls" || { echo "$f: swaync was not reloaded in place:"; cat "$FAKE/swaync-client-calls" 2>/dev/null; cat "$FAKE/out"; return 1; }
    alive "$swaync_pid" || { echo "$f: swaync was restarted instead of reloaded"; return 1; }
    reasons > "$FAKE/reasons"
    ! grep -q 'swaync' "$FAKE/reasons" || { echo "$f: still flagged after reload:"; cat "$FAKE/reasons"; return 1; }
    prompt || { cat "$FAKE/prompt-out"; return 1; }
    ! grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
    # A later settings change after that reload is stale again until the next reload.
    sleep 0.2
    if [[ $f == config.json ]]; then
      printf '{"later": true}\n' > "$HOME_DIR/.config/swaync/$f"
    else
      printf '/* later */\\n' >> "$HOME_DIR/.config/swaync/$f"
    fi
    reasons > "$FAKE/reasons"
    grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "$f: later change not flagged:"; reasons; return 1; }
  done
}


# Record, at the moment swaync-client runs, whether the rendered config already contains
# the template change. The rendered file is what swaync reads since #287.
swaync_client_stub_records_rendered() {
  cat > "$FAKE/bin/swaync-client" <<STUB
#!/usr/bin/env bash
rendered="\$HOME/.config/demiarch/swaync-config.json"
if [[ -f \$rendered ]] && grep -q '"timeout": 3' "\$rendered"; then
  printf 'rendered-before-reload yes\\n' >> "$FAKE/swaync-client-calls"
else
  printf 'rendered-before-reload no\\n' >> "$FAKE/swaync-client-calls"
fi
printf 'swaync-client %s\\n' "\$*" >> "$FAKE/swaync-client-calls"
exit \${SWAYNC_CLIENT_RC:-0}
STUB
  chmod +x "$FAKE/bin/swaync-client"
}

swaync_template_change_reaches_rendered_config_before_reload() {
  setup; start_daemons
  swaync_client_stub_records_rendered
  cp "$repo/desktops/shared/hypr/notifications.sh" "$HOME_DIR/.config/hypr/notifications.sh"
  chmod +x "$HOME_DIR/.config/hypr/notifications.sh"
  cp "$repo/desktops/shared/swaync/config.json" "$HOME_DIR/.config/swaync/config.json"
  mkdir -p "$HOME_DIR/.config/demiarch"
  printf 'top-left\n' > "$HOME_DIR/.config/demiarch/notification-position"
  env HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" bash "$HOME_DIR/.config/hypr/notifications.sh" render >/dev/null
  start_as bash -c 'exec -a swaync sleep 600'
  sleep 0.3
  python3 - "$HOME_DIR/.config/swaync/config.json" <<'PY'
import json, sys
p = sys.argv[1]
c = json.load(open(p, encoding="utf-8"))
c["timeout"] = 3
json.dump(c, open(p, "w", encoding="utf-8"), indent=2)
PY
  reasons > "$FAKE/reasons"
  grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "template change not seen before reload:"; reasons; return 1; }
  refresh || { cat "$FAKE/out"; return 1; }
  grep -qx 'rendered-before-reload yes' "$FAKE/swaync-client-calls" || { echo "rendered config did not have the template change before swaync-client:"; cat "$FAKE/swaync-client-calls" 2>/dev/null; cat "$HOME_DIR/.config/demiarch/swaync-config.json" 2>/dev/null; cat "$FAKE/out"; return 1; }
  grep -qx 'swaync-client -R -rs' "$FAKE/swaync-client-calls" || { echo "swaync was not reloaded in place:"; cat "$FAKE/swaync-client-calls" 2>/dev/null; return 1; }
  python3 - "$HOME_DIR/.config/demiarch/swaync-config.json" <<'PY' || return 1
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
if c.get("timeout") != 3 or c.get("positionX") != "left" or c.get("positionY") != "top":
    print("rendered config lost the change or the saved position:", c.get("timeout"), c.get("positionX"), c.get("positionY"))
    raise SystemExit(1)
PY
  [[ -f $RT/demiarch-swaync-reloaded ]] || { echo "successful reload was not recorded"; cat "$FAKE/out"; return 1; }
  reasons > "$FAKE/reasons"
  ! grep -q 'swaync' "$FAKE/reasons" || { echo "still flagged after rendered reload:"; cat "$FAKE/reasons"; return 1; }
}

swaync_render_failure_does_not_record_reload() {
  setup; start_daemons
  swaync_client_stub
  cp "$repo/desktops/shared/hypr/notifications.sh" "$HOME_DIR/.config/hypr/notifications.sh"
  chmod +x "$HOME_DIR/.config/hypr/notifications.sh"
  cp "$repo/desktops/shared/swaync/config.json" "$HOME_DIR/.config/swaync/config.json"
  mkdir -p "$HOME_DIR/.config/demiarch"
  env HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" bash "$HOME_DIR/.config/hypr/notifications.sh" render >/dev/null
  start_as bash -c 'exec -a swaync sleep 600'
  sleep 0.3
  printf '{ not json\n' > "$HOME_DIR/.config/swaync/config.json"
  rm -f "$RT/demiarch-swaync-reloaded"
  refresh || { cat "$FAKE/out"; return 1; }
  grep -q 'swaync config was not regenerated' "$FAKE/out" || { echo "failed render was not warned:"; cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/swaync-client-calls ]] || { echo "swaync-client ran after a failed render:"; cat "$FAKE/swaync-client-calls"; return 1; }
  [[ ! -e $RT/demiarch-swaync-reloaded ]] || { echo "failed render recorded the reload time"; return 1; }
  reasons > "$FAKE/reasons"
  grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "failed render did not keep the logout reason:"; reasons; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { echo "failed render cleared the logout prompt:"; cat "$FAKE/prompt-out"; return 1; }
}
swaync_reload_failure_still_asks_for_relog() {
  setup; start_daemons
  swaync_client_stub
  start_as bash -c 'exec -a swaync sleep 600'
  sleep 0.3
  printf '{"changed": true}\n' > "$HOME_DIR/.config/swaync/config.json"
  SWAYNC_CLIENT_RC=1 refresh || { cat "$FAKE/out"; return 1; }
  grep -q 'swaync was not reloaded' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  reasons > "$FAKE/reasons"
  grep -q 'the settings of swaync changed' "$FAKE/reasons" || { echo "failed reload not flagged:"; reasons; return 1; }
}

mode_common_live_edit_does_not_ask_for_relog() {
  setup; start_daemons
  cat > "$HOME_DIR/.config/hypr/mode-common.lua" <<'LUA'
hl.bind("SUPER + D", hl.dsp.exec_cmd("nautilus"))
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "welcome.sh")
end)
LUA
  sleep 0.3
  reasons > /dev/null
  sleep 0.2
  sed -i 's/SUPER + D/SUPER + E/' "$HOME_DIR/.config/hypr/mode-common.lua"
  printf -- '-- live edit\\n' >> "$HOME_DIR/.config/hypr/mode-common.lua"
  reasons > "$FAKE/reasons"
  ! grep -q 'mode-common.lua' "$FAKE/reasons" || { echo "live mode-common.lua edit flagged:"; cat "$FAKE/reasons"; return 1; }
  prompt || { cat "$FAKE/prompt-out"; return 1; }
  ! grep -q 'LOG OUT AND BACK IN REQUIRED' "$FAKE/prompt-out" || { cat "$FAKE/prompt-out"; return 1; }
  # Changing a hyprland.start handler is login-only and still asks for a log out.
  sleep 0.2
  sed -i 's/welcome.sh/welcome.sh --again/' "$HOME_DIR/.config/hypr/mode-common.lua"
  reasons > "$FAKE/reasons"
  grep -q '^mode-common.lua changed' "$FAKE/reasons" || { echo "startup change in mode-common.lua not flagged:"; reasons; return 1; }
  # It stays flagged across a later live-only edit.
  sleep 0.2
  printf -- '-- another live edit\\n' >> "$HOME_DIR/.config/hypr/mode-common.lua"
  reasons > "$FAKE/reasons"
  grep -q '^mode-common.lua changed' "$FAKE/reasons" || { echo "startup change lost after live edit:"; reasons; return 1; }
  printf -- '-- updated autostart\\n' >> "$HOME_DIR/.config/hypr/autostart.lua"
  reasons > "$FAKE/reasons"
  grep -q '^autostart.lua changed' "$FAKE/reasons" || { echo "autostart.lua change not flagged:"; reasons; return 1; }
}

mode_common_startup_change_across_tarball_swap() {
  setup_tarball_toolbox
  cat > "$TOOLBOX/desktops/shared/hypr/mode-common.lua" <<'LUA'
hl.bind("SUPER + D", hl.dsp.exec_cmd("nautilus"))
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "windowpos.py")
end)
LUA
  start_daemons
  sleep 0.3
  swap_tarball_toolbox
  sed -i 's/SUPER + D/SUPER + E/' "$TOOLBOX/desktops/shared/hypr/mode-common.lua"
  local r
  r=$(reasons_with_toolbox)
  ! grep -q 'mode-common.lua' <<< "$r" || { echo "live edit across tarball swap flagged:"; printf '%s\\n' "$r"; return 1; }
  swap_tarball_toolbox
  sed -i 's/windowpos.py/windowpos.py --new/' "$TOOLBOX/desktops/shared/hypr/mode-common.lua"
  r=$(reasons_with_toolbox)
  grep -q '^mode-common.lua changed' <<< "$r" || { echo "startup change across tarball swap missed:"; printf '%s\\n' "$r"; return 1; }
}

check "update prompt: a rewritten swaync/colors.css does not ask for a log out and back in" \
  swaync_colors_change_does_not_ask_for_relog
check "live refresh: changed swaync config.json or style.css reloads swaync in place instead of asking for a log out" \
  swaync_settings_change_reloads_in_place
check "live refresh: a failed swaync reload still asks for a log out and back in" \
  swaync_reload_failure_still_asks_for_relog
check "live refresh: a swaync/config.json template change reaches the rendered config before swaync-client" \
  swaync_template_change_reaches_rendered_config_before_reload
check "live refresh: a failed swaync config render does not record the reload, so the log out prompt stays" \
  swaync_render_failure_does_not_record_reload
check "update prompt: a live-reloadable mode-common.lua edit does not ask for a log out, a hyprland.start change does" \
  mode_common_live_edit_does_not_ask_for_relog
check "tarball swap: mode-common.lua flags only a change to its hyprland.start handlers" \
  mode_common_startup_change_across_tarball_swap

echo "$passed passed, $failed failed"
(( failed == 0 ))
