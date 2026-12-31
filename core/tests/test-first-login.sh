#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the first login after a fresh install (demiArch #144): first-login.sh applies the
# Papirus-Dark icon theme (#142) and builds the Hyprland plugins (#143) on the first login, then
# loads the plugins; later logins only load them. No root, no network, no Hyprland: as in
# run-plugin-tests.sh, git talks to local repositories and Hyprland, hyprctl, make, pacman and
# notify-send are stubs; gsettings keeps its value in a file, and the screen is a stub python3.
#
#   core/tests/test-first-login.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# shellcheck disable=SC2016
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
script=$repo/desktops/shared/hypr/first-login.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}
uid=$(id -u)

# ── wiring ────────────────────────────────────────────────────────────────────────────────────
wired() {
  local d
  [[ -x $script ]] || return 1
  grep -q 'first-login.sh start' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  ! grep -q 'plugins.sh login' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  for d in floating tiling; do
    grep -q 'shared/hypr/first-login.sh:hypr/first-login.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
  grep -q -- '--setup' "$repo/desktops/shared/hypr/loading.py" || return 1
  # No one-time "please update" reminder was added.
  ! grep -qi 'please update' "$script" "$repo/desktops/shared/hypr/autostart.lua"
}
check "wired: autostart runs first-login.sh, linked on both desktops, no update reminder" wired

# ── fake world ────────────────────────────────────────────────────────────────────────────────
git_env=(GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t)
mkdir -p "$work/github/hyprland-plugins" "$work/github/hypr-dynamic-cursors"
for dir in borders-plus-plus hyprfocus hyprbars; do
  mkdir -p "$work/github/hyprland-plugins/$dir"
  printf 'all:\n# build: echo built-%s > %s.so\n' "$dir" "$dir" > "$work/github/hyprland-plugins/$dir/Makefile"
done
# hyprbars as pinned (2e03a09), so demiArch's hyprbars patch applies to it as it does to the real source.
cp "$here/fixtures/hyprbars-2e03a09/"* "$work/github/hyprland-plugins/hyprbars/"
printf 'all:\n# build: mkdir -p out && echo built-cursors > out/dynamic-cursors.so\n' > "$work/github/hypr-dynamic-cursors/Makefile"
for r in hyprland-plugins hypr-dynamic-cursors; do
  env "${git_env[@]}" git -C "$work/github/$r" init -q -b main
  env "${git_env[@]}" git -C "$work/github/$r" add -A
  env "${git_env[@]}" git -C "$work/github/$r" commit -q -m one
done
rev_plugins=$(git -C "$work/github/hyprland-plugins" rev-parse HEAD)
rev_cursors=$(git -C "$work/github/hypr-dynamic-cursors" rev-parse HEAD)
git_config=(GIT_CONFIG_COUNT=3
  GIT_CONFIG_KEY_0="url.file://$work/github/.insteadOf" GIT_CONFIG_VALUE_0=https://github.com/hyprwm/
  GIT_CONFIG_KEY_1=uploadpack.allowAnySHA1InWant GIT_CONFIG_VALUE_1=true
  GIT_CONFIG_KEY_2="url.file://$work/github/.insteadOf" GIT_CONFIG_VALUE_2=https://github.com/VirtCode/)

stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }
stub Hyprland 'if [[ $1 == --version-json ]]; then
  printf "{\"branch\":\"main\",\"commit\":\"%s\",\"abiHash\":\"%s\"}\n" "$(cat "$FAKE/hl-commit")" "$(cat "$FAKE/hl-abi")"
fi'
stub hyprctl 'echo "hyprctl $*" >> "$FAKE/calls"
case $1 in
  version) printf "{\"commit\":\"%s\",\"abiHash\":\"%s\"}\n" "$(cat "$FAKE/run-commit")" "$(cat "$FAKE/hl-abi")" ;;
  plugin) [[ $2 == list ]] && cat "$FAKE/loaded" 2>/dev/null; [[ $2 == load ]] && { echo "Plugin $(basename "$3" .so) by x:" >> "$FAKE/loaded"; echo ok; } ;;
esac
exit 0'
stub make 'echo "make $*" >> "$FAKE/calls"
[[ -e $FAKE/make-slow ]] && sleep "$(cat "$FAKE/make-slow")"
[[ -e $FAKE/make-broken ]] && { echo "error: nothing to do"; exit 2; }
dir=.; [[ $1 == -C ]] && { dir=$2; shift 2; }
cd "$dir" && sh -c "$(sed -n "s/^# build: //p" Makefile)"'
stub g++ 'exit 0'
stub pkg-config '[[ $1 == --exists && $2 == hyprland ]] && exit 0; exit 1'
stub pacman '[[ $1 == -Q ]] && { for p in "${@:2}"; do echo "$p $(cat "$FAKE/pkgver")"; done; }; exit 0'
stub notify-send 'echo "notify-send $*" >> "$FAKE/calls"'
stub sudo 'echo "sudo $*" >> "$FAKE/calls"; exit 1'
stub gsettings 'echo "gsettings $*" >> "$MOCK_LOG"
case $1 in
  list-keys) echo icon-theme; echo gtk-theme ;;
  get) printf "'"'"'%s'"'"'\n" "$(cat "$MOCK_VALUE")" ;;
  set) echo "$4" > "$MOCK_VALUE" ;;
esac'
# The screen: records that it was started, and ends on SIGUSR1 like loading.py.
stub python3 'echo "python3 $*" >> "$FAKE/calls"
date +%s.%N > "$FAKE/screen-at"
trap "echo screen-ended >> \"$FAKE/calls\"; exit 0" USR1
while :; do sleep 0.05; done'

fresh() {  # a fresh install: nothing built, gsettings on Adwaita, a session bus
  FAKE=$work/m.$RANDOM$RANDOM
  mkdir -p "$FAKE/home/.config/hypr" "$work/run/$uid"
  rm -f "$work/run/$uid/bus"
  python3 -c 'import socket, sys; s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$work/run/$uid/bus"
  echo c0ffee > "$FAKE/hl-commit"; echo c0ffee > "$FAKE/run-commit"; echo abiA > "$FAKE/hl-abi"; echo 0.57.2-4 > "$FAKE/pkgver"
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  cat > "$FAKE/plugins.manifest" <<EOF2
hyprland 0.57.2 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947
borders-plus-plus https://github.com/hyprwm/hyprland-plugins $rev_plugins borders-plus-plus borders-plus-plus/borders-plus-plus.so both 0.57.2
hyprfocus         https://github.com/hyprwm/hyprland-plugins $rev_plugins hyprfocus hyprfocus/hyprfocus.so both 0.57.2
hyprbars          https://github.com/hyprwm/hyprland-plugins $rev_plugins hyprbars hyprbars/hyprbars.so standard 0.57.2
dynamic-cursors   https://github.com/VirtCode/hypr-dynamic-cursors $rev_cursors . out/dynamic-cursors.so both -
EOF2
  ln -sfn "$repo/desktops/floating/mode.lua" "$FAKE/home/.config/hypr/mode.lua"
  # The install writes this marker in the chroot, only for a fresh install.
  mkdir -p "$(state)"; : > "$(state)/first-login-fresh"
  export FAKE MOCK_LOG=$FAKE/gsettings.log MOCK_VALUE=$FAKE/gsettings.value
  : > "$MOCK_LOG"; echo Adwaita > "$MOCK_VALUE"
}
state() { echo "$FAKE/home/.local/state/demiarch"; }
data() { echo "$FAKE/home/.local/share/demiarch/plugins"; }
# fl ARGS...: first-login.sh as the account, on the fake machine
fl() {
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" MOCK_LOG="$MOCK_LOG" MOCK_VALUE="$MOCK_VALUE" \
    DEMIARCH_RUN_USER_ROOT="$work/run" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    XDG_RUNTIME_DIR="$work/run/$uid" \
    "${git_env[@]}" "${git_config[@]}" "$script" "$@" > "$FAKE/out" 2>&1 < /dev/null
}
built_all() { local n; for n in borders-plus-plus hyprfocus hyprbars dynamic-cursors; do [[ -f $(data)/$n.so ]] || return 1; done; }
loaded_all() { local n; for n in borders-plus-plus hyprfocus hyprbars dynamic-cursors; do grep -q "Plugin $n " "$FAKE/loaded" || return 1; done; }
screen_started() { grep -q '^python3 .*--setup' "$FAKE/calls"; }

first_login_finishes_both() {
  fresh
  fl start || return 1
  [[ $(cat "$MOCK_VALUE") == Papirus-Dark ]] || return 1
  [[ -e $(state)/icon-theme-default && -e $(state)/first-login-done ]] || return 1
  built_all && loaded_all || return 1
  ! grep -q '^notify-send' "$FAKE/calls" || return 1
  ! grep -qE '^(sudo|doas|pkexec)' "$FAKE/calls" || return 1
  ! screen_started || return 1
  grep -q '^result=done' "$(state)/first-login-status" && grep -q '^plugin_build_seconds=' "$(state)/first-login-status"
}
check "first login: icon theme applied, plugins built and loaded, no notification, no screen when quick" first_login_finishes_both

later_login_only_loads() {
  local makes
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  fl start || return 1
  makes=$(grep -c '^make' "$FAKE/calls" || true)
  [[ $makes == 0 ]] && loaded_all && [[ $(grep -c '^gsettings set' "$MOCK_LOG" || true) == 1 ]]
}
check "later login: only loads the plugins, builds nothing" later_login_only_loads

existing_install_is_quiet() {
  # An install that already ran an update: icons settled, plugins built.
  fresh
  mkdir -p "$(state)"; echo Papirus-Dark > "$(state)/icon-theme-default"; echo Papirus-Dark > "$MOCK_VALUE"
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    "${git_env[@]}" "${git_config[@]}" "$repo/desktops/shared/hypr/plugins.sh" build >/dev/null 2>&1 || return 1
  : > "$FAKE/calls"
  fl start || return 1
  [[ $(grep -c '^make' "$FAKE/calls" || true) == 0 ]] && ! screen_started && [[ -e $(state)/first-login-done ]]
}
check "install that already updated: first login after the update is quick and shows no screen" existing_install_is_quiet

hand_picked_theme_kept() {
  fresh
  echo Papirus-Light > "$MOCK_VALUE"
  fl start || return 1
  [[ $(cat "$MOCK_VALUE") == Papirus-Light ]]
}
check "icon theme picked by hand is kept" hand_picked_theme_kept

slow_setup_opens_no_screen() {
  fresh
  echo 1 > "$FAKE/make-slow"
  HYPRLAND_INSTANCE_SIGNATURE=session-a fl start || return 1
  ! grep -q '^python3 .*loading\.py' "$FAKE/calls" && built_all && loaded_all || return 1
  # It reports its progress for the login loading screen, tagged with this session.
  [[ $(cat "$work/run/$uid/demiarch-first-login.$uid.started") == session-a ]] || return 1
  [[ $(cat "$work/run/$uid/demiarch-first-login.$uid.ended") == session-a ]]
}
check "slow setup: first-login.sh opens no screen of its own and reports start and end" slow_setup_opens_no_screen

failed_build_retries() {
  fresh
  : > "$FAKE/make-broken"
  fl start || return 1
  [[ ! -e $(state)/first-login-done ]] && grep -q '^result=retry' "$(state)/first-login-status" || return 1
  ! grep -q '^notify-send' "$FAKE/calls" || return 1   # no "Run: demiarch update" while a retry is left
  grep -q 'demiarch update' "$(state)/plugins-login.log" || return 1   # still logged
  rm -f "$FAKE/make-broken"
  fl start || return 1
  [[ -e $(state)/first-login-done ]] && built_all && grep -q '^try=2' "$(state)/first-login-status"
}
check "failed plugin build: tried again at the next login, done once it builds" failed_build_retries

gives_up_after_tries() {
  fresh
  : > "$FAKE/make-broken"
  fl start; fl start
  ! grep -q '^notify-send' "$FAKE/calls" || return 1
  : > "$FAKE/calls"
  fl start
  grep -q '^result=gave-up' "$(state)/first-login-status" || return 1
  grep -q '^notify-send.*demiarch update' "$FAKE/calls" || return 1   # tries used up: the notice is allowed
  : > "$FAKE/calls"
  fl start || return 1
  [[ $(grep -c '^make' "$FAKE/calls" || true) == 0 ]] || return 1
  fl status; grep -q 'left to demiarch update' "$FAKE/out"
}
check "after 3 failed logins: left to demiarch update, later logins only load" gives_up_after_tries

no_bus_retries() {
  fresh
  rm -f "$work/run/$uid/bus"
  fl start || return 1
  [[ $(cat "$MOCK_VALUE") == Adwaita && ! -e $(state)/first-login-done ]]
}
check "no session bus: gsettings untouched, setup stays pending for the next login" no_bus_retries

plugins_turned_off() {
  fresh
  mkdir -p "$(state)"; : > "$(state)/plugins-skip"
  fl start || return 1
  [[ ! -e $(data)/borders-plus-plus.so && -e $(state)/first-login-done && $(cat "$MOCK_VALUE") == Papirus-Dark ]]
}
check "plugins turned off (plugins-skip): not built, icon theme still applied" plugins_turned_off

commands_change_nothing() {
  fresh
  fl status; grep -q 'pending' "$FAKE/out" || return 1
  fl dry-run; grep -q 'first-login setup' "$FAKE/out" || return 1
  fl log; grep -q 'No first-login run yet' "$FAKE/out" || return 1
  [[ ! -e $(state)/first-login-tries && ! -e $(data)/borders-plus-plus.so && $(cat "$MOCK_VALUE") == Adwaita ]] || return 1
  fl start >/dev/null
  fl status; grep -q 'First login setup: done' "$FAKE/out" || return 1
  fl log; grep -q 'plugins: built in' "$FAKE/out" || return 1
  fl reset
  fl dry-run; grep -q 'first-login setup' "$FAKE/out"
}
check "status, dry-run, log and reset report the state and change nothing else" commands_change_nothing

existing_install_missing_plugins_builds() {
  # An existing install that gets first-login.sh through an update: no fresh marker, plugins missing.
  fresh
  rm -f "$(state)/first-login-fresh"
  echo 1 > "$FAKE/make-slow"
  fl start || return 1
  ! grep -q '^python3 .*loading\.py' "$FAKE/calls" && built_all && loaded_all && [[ -e $(state)/first-login-done ]]
}
check "existing install without the fresh marker: missing plugins are built, with no screen" existing_install_missing_plugins_builds

phases_reported() {
  fresh
  echo 1 > "$FAKE/make-slow"
  local phase=$work/run/$uid/demiarch-first-login.$uid.phase pid i
  rm -f "$phase" "$work/phases"
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" MOCK_LOG="$MOCK_LOG" MOCK_VALUE="$MOCK_VALUE" \
    DEMIARCH_RUN_USER_ROOT="$work/run" XDG_RUNTIME_DIR="$work/run/$uid" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    HYPRLAND_INSTANCE_SIGNATURE=session-b "${git_env[@]}" "${git_config[@]}" "$script" start > /dev/null 2>&1 < /dev/null &
  pid=$!
  for (( i = 0; i < 150; i++ )); do
    if [[ -f $phase ]]; then sed -n '2p' "$phase" >> "$work/phases"; fi
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.05
  done
  wait "$pid"
  grep -qx 'Setting up' "$work/phases" && grep -qx 'Building Hyprland plugins' "$work/phases" || return 1
  [[ $(head -n 1 "$phase") == session-b ]]
}
check "setup reports its steps: Setting up, then Building Hyprland plugins" phases_reported

killed_setup_reports_end() {
  fresh
  echo 20 > "$FAKE/make-slow"
  local pid i ended=$work/run/$uid/demiarch-first-login.$uid.ended
  rm -f "$ended"
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" MOCK_LOG="$MOCK_LOG" MOCK_VALUE="$MOCK_VALUE" \
    DEMIARCH_RUN_USER_ROOT="$work/run" XDG_RUNTIME_DIR="$work/run/$uid" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    HYPRLAND_INSTANCE_SIGNATURE=session-c "${git_env[@]}" "${git_config[@]}" "$script" start > /dev/null 2>&1 < /dev/null &
  pid=$!
  for (( i = 0; i < 100; i++ )); do [[ -f $work/run/$uid/demiarch-first-login.$uid.started ]] && break; sleep 0.1; done
  sleep 0.5
  kill -TERM "$pid"; wait "$pid"
  pkill -KILL -P "$pid" 2>/dev/null
  pkill -KILL -f "$FAKE" 2>/dev/null
  [[ $(cat "$ended" 2>/dev/null) == session-c ]] && ! grep -q '^python3 .*loading\.py' "$FAKE/calls"
}
check "first-login.sh stopped: it reports the end so the loading screen does not wait" killed_setup_reports_end

tree_of() {  # every descendant pid of $1
  local c
  for c in $(pgrep -P "$1" 2>/dev/null); do echo "$c"; tree_of "$c"; done
}
term_stops_build_tree() {
  fresh
  echo 60 > "$FAKE/make-slow"
  local pid i t0 worker kids p alive
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" MOCK_LOG="$MOCK_LOG" MOCK_VALUE="$MOCK_VALUE" \
    DEMIARCH_RUN_USER_ROOT="$work/run" XDG_RUNTIME_DIR="$work/run/$uid" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    HYPRLAND_INSTANCE_SIGNATURE=session-d "${git_env[@]}" "${git_config[@]}" "$script" start > /dev/null 2>&1 < /dev/null &
  pid=$!
  for (( i = 0; i < 200; i++ )); do grep -q '^make' "$FAKE/calls" && break; sleep 0.1; done
  sleep 0.3
  worker=$(pgrep -P "$pid" | head -n 1)
  kids=$(tree_of "$pid")
  # The build (make) and its sleep are running below the worker.
  [[ -n $worker ]] && (( $(echo "$kids" | grep -c .) >= 3 )) || { kill -TERM "$pid"; return 1; }
  # The worker leads its own process group.
  [[ $(awk '{ sub(/.*\) /, ""); print $3 }' "/proc/$worker/stat") == "$worker" ]] || { kill -TERM "$pid"; return 1; }
  t0=$(date +%s%N)
  kill -TERM "$pid"
  for (( i = 0; i < 100; i++ )); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
  wait "$pid"
  sleep 0.3
  alive=no
  for p in $kids; do
    st=$(awk '/^State:/ { print $2 }' "/proc/$p/status" 2>/dev/null)
    [[ -n $st && $st != Z ]] && alive=yes
  done
  pkill -KILL -f "$FAKE" 2>/dev/null
  [[ $alive == no ]] && (( ($(date +%s%N) - t0) / 1000000 < 5000 ))
}
check "SIGTERM during the first-login build: the worker and its whole child tree exit promptly" term_stops_build_tree

no_second_overlay() {
  ! grep -qE '^[[:space:]]*(python3?|exec).*loading\.py' "$script" && ! grep -q -- '--setup' "$script"
}
check "first-login.sh never launches loading.py: only loading.sh opens the loading screen" no_second_overlay

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
