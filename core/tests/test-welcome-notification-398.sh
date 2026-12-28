#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the welcome notification (issue #398): it shows once, on the first login, and not on
# later logins. mode-common.lua starts welcome.sh at hyprland.start; welcome.sh shows the
# notification only when ~/.local/state/demiarch/welcome-shown does not exist yet, and writes
# that marker. No Hyprland session: notify-send is a stand-in on PATH, and mode-common.lua is
# loaded under a stubbed hl.
#
#   core/tests/test-welcome-notification-398.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/.." && pwd)
hypr=$repo/desktops/shared/hypr
script=$hypr/welcome.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

mkdir -p "$work/bin"
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$NOTIFY_LOG"
MOCK
chmod +x "$work/bin/notify-send"

# The stand-in log records the arguments without the program name.
shown_text='demiArch Click Apps or press Super+Space to open programs. Super+/ lists the keys.'

# fresh NAME: a new fake home with an empty notification log.
fresh() {
  FAKE=$work/$1
  rm -rf "$FAKE"
  mkdir -p "$FAKE/home"
  : > "$FAKE/notify.log"
  export FAKE
}
marker() { printf '%s' "$FAKE/home/.local/state/demiarch/welcome-shown"; }
shown() { grep -c . "$FAKE/notify.log" 2>/dev/null || true; }

# login [VAR=VALUE...]: one Hyprland session start running welcome.sh as the account.
login() {
  env -u XDG_STATE_HOME HOME="$FAKE/home" NOTIFY_LOG="$FAKE/notify.log" DEMIARCH_WELCOME_DELAY=0 \
    PATH="$work/bin:$PATH" "$@" bash "$script" > "$FAKE/out" 2>&1
}

wired() {
  grep -qF 'hl.exec_cmd(hypr .. "welcome.sh")' "$hypr/mode-common.lua" || return 1
  ! grep -q 'notify-send demiArch' "$hypr/mode-common.lua" || return 1
  [[ -x $script ]] || return 1
  local d
  for d in floating tiling; do
    grep -q 'shared/hypr/welcome.sh:hypr/welcome.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
}

first_login_shows_once() {
  fresh first
  login
  [[ $(shown) == 1 ]] && grep -qxF "$shown_text" "$FAKE/notify.log" && [[ -f $(marker) && ! -L $(marker) ]]
}

later_logins_quiet() {
  fresh later
  login; login; login
  [[ $(shown) == 1 ]]
}

marker_survives_and_is_private() {
  fresh private
  login
  [[ $(stat -c '%a' "$(marker)") == 600 ]] || return 1
  # Nothing left beside the marker.
  [[ $(find "$FAKE/home/.local/state/demiarch" -mindepth 1 | wc -l) == 1 ]]
}

xdg_state_home_honoured() {
  fresh xdg
  mkdir -p "$FAKE/xdg-state"
  login XDG_STATE_HOME="$FAKE/xdg-state"
  login XDG_STATE_HOME="$FAKE/xdg-state"
  [[ $(shown) == 1 && -f $FAKE/xdg-state/demiarch/welcome-shown && ! -e $(marker) ]]
}

existing_state_dir_kept() {
  fresh existing
  mkdir -p "$FAKE/home/.local/state/demiarch"
  printf 'tiling\n' > "$FAKE/home/.local/state/demiarch/desktop-mode"
  login; login
  [[ $(shown) == 1 && $(cat "$FAKE/home/.local/state/demiarch/desktop-mode") == tiling ]]
}

concurrent_starts_show_once() {
  fresh concurrent
  local i pids=()
  for (( i = 0; i < 8; i++ )); do
    login &
    pids+=($!)
  done
  for i in "${pids[@]}"; do wait "$i" || true; done
  [[ $(shown) == 1 && -f $(marker) ]]
}

symlink_marker_not_followed() {
  fresh symlink
  mkdir -p "$FAKE/home/.local/state/demiarch"
  printf 'keep\n' > "$FAKE/target"
  ln -s "$FAKE/target" "$(marker)"
  login
  [[ $(shown) == 0 && $(cat "$FAKE/target") == keep && -L $(marker) ]]
}

dangling_symlink_marker_not_followed() {
  fresh dangling
  mkdir -p "$FAKE/home/.local/state/demiarch"
  ln -s "$FAKE/missing" "$(marker)"
  login
  [[ $(shown) == 0 && ! -e $FAKE/missing && -L $(marker) ]]
}

symlink_state_dir_not_written_through() {
  fresh statedir
  mkdir -p "$FAKE/home/.local/state" "$FAKE/elsewhere"
  ln -s "$FAKE/elsewhere" "$FAKE/home/.local/state/demiarch"
  login
  [[ -z $(ls -A "$FAKE/elsewhere") ]]
}

no_home_still_shows() {
  fresh nohome
  env -u HOME -u XDG_STATE_HOME NOTIFY_LOG="$FAKE/notify.log" DEMIARCH_WELCOME_DELAY=0 \
    PATH="$work/bin:$PATH" bash "$script" > "$FAKE/out" 2>&1
  [[ $(shown) == 1 ]]
}


link_failure_without_marker_still_shows() {
  fresh lnfail
  cat > "$work/bin/ln" <<'MOCK'
#!/usr/bin/env bash
exit 1
MOCK
  chmod +x "$work/bin/ln"
  login
  local rc=0
  [[ $(shown) == 1 && ! -e $(marker) ]] || rc=1
  rm -f "$work/bin/ln"
  return $rc
}

# notify_fails_then_next_login_shows: notify-send fails on the first login, so the marker it
# claimed is removed; the next login, with notify-send working, shows the welcome notification
# and keeps the marker.
notify_fails_then_next_login_shows() {
  fresh notifyfail
  cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 1
MOCK
  login
  local rc=$? first_gone=0
  [[ $rc == 0 && $(shown) == 0 && ! -e $(marker) && ! -L $(marker) ]] && first_gone=1
  [[ $(find "$FAKE/home/.local/state/demiarch" -mindepth 1 2>/dev/null | wc -l) == 0 ]] || first_gone=0
  cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$NOTIFY_LOG"
MOCK
  login; login
  (( first_gone )) && [[ $(shown) == 1 && -f $(marker) && ! -L $(marker) ]]
}

# terminated_during_delay_releases_marker SIGNAL: the first login is sent SIGNAL during the
# delay, before notify-send runs. The marker is removed, and the next login shows the welcome
# notification and keeps the marker.
terminated_during_delay_releases_marker() {
  local sig=$1 pid i released=0
  fresh "term-$sig"
  env -u XDG_STATE_HOME HOME="$FAKE/home" NOTIFY_LOG="$FAKE/notify.log" DEMIARCH_WELCOME_DELAY=30 \
    PATH="$work/bin:$PATH" bash "$script" > "$FAKE/out" 2>&1 &
  pid=$!
  for (( i = 0; i < 100; i++ )); do
    [[ -e $(marker) ]] && break
    sleep 0.05
  done
  [[ -e $(marker) ]] || { kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; return 1; }
  kill -"$sig" "$pid"
  wait "$pid" || true
  [[ $(shown) == 0 && ! -e $(marker) && ! -L $(marker) ]] && released=1
  login; login
  (( released )) && [[ $(shown) == 1 && -f $(marker) ]]
}

# mode-common.lua under a stubbed hl: the start handler runs welcome.sh from ~/.config/hypr.
lua_starts_welcome() {
  command -v lua >/dev/null 2>&1 || command -v lua5.4 >/dev/null 2>&1 || { echo "lua not installed"; return 1; }
  local lua=lua
  command -v lua >/dev/null 2>&1 || lua=lua5.4
  fresh lua
  cat > "$FAKE/stub.lua" <<'LUA'
local started = {}
local function noop() end
local function stub()
  return setmetatable({}, { __index = function() return stub() end, __call = function() return stub() end })
end
hl = setmetatable({
  on = function(event, fn) if event == "hyprland.start" then started[#started + 1] = fn end end,
  exec_cmd = function(cmd) print("exec " .. tostring(cmd)) end,
}, { __index = function() return stub() end })
dofile(arg[1])
for _, fn in ipairs(started) do pcall(fn) end
LUA
  local mode out
  for mode in floating tiling; do
    mkdir -p "$FAKE/home/.config/hypr"
    cp "$repo/desktops/$mode/mode.lua" "$FAKE/home/.config/hypr/mode.lua"
    cp "$hypr/mode-common.lua" "$FAKE/home/.config/hypr/mode-common.lua"
    out=$(HOME="$FAKE/home" "$lua" "$FAKE/stub.lua" "$FAKE/home/.config/hypr/mode.lua" 2>&1) || { echo "$out"; return 1; }
    grep -qxF "exec $FAKE/home/.config/hypr/welcome.sh" <<< "$out" || { echo "$mode: $out"; return 1; }
    grep -q 'notify-send' <<< "$out" && { echo "$mode: still notifies directly"; return 1; }
  done
  return 0
}

check "wired: mode-common.lua runs welcome.sh, linked on both desktops" wired
check "first login: the welcome notification shows and the marker is written" first_login_shows_once
check "later logins: the welcome notification does not repeat" later_logins_quiet
check "marker is private (0600) and leaves no temporary file" marker_survives_and_is_private
check "XDG_STATE_HOME: the marker goes there" xdg_state_home_honoured
check "existing state directory: other state kept, shown once" existing_state_dir_kept
check "sessions starting together: shown once" concurrent_starts_show_once
check "marker is a symlink: not followed, nothing shown" symlink_marker_not_followed
check "marker is a dangling symlink: target not created" dangling_symlink_marker_not_followed
check "state directory is a symlink: nothing written through it" symlink_state_dir_not_written_through
check "no HOME and no XDG_STATE_HOME: still shows" no_home_still_shows
check "hard link fails and no marker: still shows" link_failure_without_marker_still_shows
check "notify-send fails: marker removed, next login shows it and keeps the marker" notify_fails_then_next_login_shows
check "SIGTERM during the delay: marker removed, next login shows it" terminated_during_delay_releases_marker TERM
check "mode-common.lua: hyprland.start runs welcome.sh in both modes" lua_starts_welcome

echo "Passed: $passed, Failed: $failed"
(( failed == 0 ))
