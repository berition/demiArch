#!/usr/bin/env bash
# shellcheck disable=SC2016
# Notifications popup position (demiArch #287): swaync popups default to the bottom right
# corner, and notifications.sh saves a position (bottom-right, top-right, bottom-left,
# top-left, top-center, bottom-center) in ~/.config/demiarch/notification-position, renders
# the swaync config into ~/.config/demiarch/swaync-config.json without touching the linked
# ~/.config/swaync/config.json, and reloads swaync. Covers the CLI (status, get, set,
# --dry-run, invalid input), start, live reload and replace (mocked), the rofi menu, profile
# links, autostart, and the Settings Hub entry. Mock swaync, swaync-client, rofi and
# notify-send. No Hyprland session, no swaync.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
script=$shared/hypr/notifications.sh
shipped=$shared/swaync/config.json

work=$(mktemp -d)
trap 'rm -rf "$work"; [[ -z ${fake_pid:-} ]] || kill "$fake_pid" 2>/dev/null' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

home=$work/home
mock=$work/mock
mkdir -p "$home/.config/swaync" "$home/.config/hypr" "$mock" "$work/bin" "$work/run"
# ~/.config/swaync/config.json and style.css are links into the toolbox, as after converge.
ln -s "$shipped" "$home/.config/swaync/config.json"
ln -s "$shared/swaync/style.css" "$home/.config/swaync/style.css"
ln -s "$shared/swaync/colors.css" "$home/.config/swaync/colors.css"
shipped_sum=$(sha256sum "$shipped")

cat > "$work/bin/swaync" <<'MOCK'
#!/usr/bin/env bash
printf 'swaync %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$work/bin/swaync-client" <<'MOCK'
#!/usr/bin/env bash
printf 'swaync-client %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
cat > "$work/bin/rofi" <<'MOCK'
#!/usr/bin/env bash
cat > "$MOCK/rofi-rows"
printf '%s\n' "$*" >> "$MOCK/rofi-args"
[[ -n ${ROFI_ANSWER:-} ]] || exit 1
printf '%s\n' "$ROFI_ANSWER"
MOCK
chmod +x "$work/bin/"*
: > "$mock/log"

export MOCK=$mock HOME=$home XDG_CONFIG_HOME=$home/.config XDG_RUNTIME_DIR=$work/run
export PATH=$work/bin:$PATH
unset HYPRLAND_INSTANCE_SIGNATURE DEMIARCH_ROFI_ANCHOR ROFI_ANSWER || true

setting=$home/.config/demiarch/notification-position
rendered=$home/.config/demiarch/swaync-config.json
run() { bash "$script" "$@"; }

pos_is() {
  python3 - "$rendered" "$1" "$2" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
assert c["positionX"] == sys.argv[2] and c["positionY"] == sys.argv[3], (c["positionX"], c["positionY"])
assert c["control-center-positionX"] == "right" and c["control-center-positionY"] == "bottom"
PY
}

# ── shipped default ──────────────────────────────────────────────────────────────────────
shipped_default() {
  python3 - "$shipped" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
assert (c["positionX"], c["positionY"]) == ("right", "bottom")
assert (c["control-center-positionX"], c["control-center-positionY"]) == ("right", "bottom")
assert c["control-center-margin-bottom"] == 12 and c["control-center-margin-right"] == 12
PY
}
check "shipped swaync config: popups bottom right, control center stays bottom right with its bar margins" shipped_default
check "style: popups keep a small gap from the top bar and get the same gap above the bottom bar" \
  bash -c 'grep -q "padding-top: 8px;" "$1" && grep -q "padding-bottom: 8px;" "$1"' _ "$shared/swaync/style.css"

check "default: get prints bottom-right when nothing is saved" bash -c '[[ $(bash "$1" get) == bottom-right ]]' _ "$script"
check "default: status names the position, popup corner and control center corner" \
  bash -c '[[ $(bash "$1" status) == "$(printf "Notification position: bottom-right\npositionX: right\npositionY: bottom\nControl center: right bottom")" ]]' _ "$script"
check "default: reading does not create the saved file or the rendered config" \
  bash -c '[[ ! -e $1 && ! -e $2 ]]' _ "$setting" "$rendered"

# ── render and start ─────────────────────────────────────────────────────────────────────
check "render: prints the rendered config path and writes valid JSON" \
  bash -c '[[ $(bash "$1" render) == "$2" ]] && python3 -m json.tool "$2" >/dev/null' _ "$script" "$rendered"
check "render: default rendered config puts popups bottom right" pos_is right bottom
check "render: the linked swaync config is unchanged and still a link" \
  bash -c '[[ -L $1 && $(sha256sum "$2") == "$3" ]]' _ "$home/.config/swaync/config.json" "$shipped" "$shipped_sum"

start_uses_rendered() {
  : > "$mock/log"
  run start || return 1
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q '^swaync ' "$mock/log" && break; sleep 0.1; done
  grep -qx "swaync -c $rendered -s $home/.config/swaync/style.css" "$mock/log"
}
check "start: starts swaync with the rendered config and the shipped stylesheet" start_uses_rendered

# ── set: all six positions ───────────────────────────────────────────────────────────────
declare -A want=([bottom-right]="right bottom" [top-right]="right top" [bottom-left]="left bottom"
                 [top-left]="left top" [top-center]="center top" [bottom-center]="center bottom")
for p in bottom-right top-right bottom-left top-left top-center bottom-center; do
  read -r x y <<< "${want[$p]}"
  set_one() {
    run set "$p" >/dev/null || return 1
    [[ $(run get) == "$p" && $(cat "$setting") == "$p" ]] || return 1
    python3 -m json.tool "$rendered" >/dev/null || return 1
    pos_is "$x" "$y" || return 1
    [[ -L $home/.config/swaync/config.json && $(sha256sum "$shipped") == "$shipped_sum" ]]
  }
  check "set $p: saves the choice and renders positionX $x, positionY $y, control center unchanged, link untouched" set_one
done

status_top_left() {
  run set top-left >/dev/null
  [[ $(run status) == "$(printf 'Notification position: top-left\npositionX: left\npositionY: top\nControl center: right bottom')" ]]
}
check "status: reports a saved position and its corner" status_top_left

invalid_saved() {
  printf 'middle\n' > "$setting"
  local g; g=$(run get)
  run render >/dev/null || return 1
  [[ $g == bottom-right ]] && pos_is right bottom
}
check "an invalid saved position reads as the default bottom-right" invalid_saved

# ── dry-run and invalid input ────────────────────────────────────────────────────────────
dry_run() {
  run set bottom-left >/dev/null
  local out; out=$(run set top-center --dry-run) || return 1
  [[ $out == "dry-run: would set notification position from bottom-left to top-center and reload swaync" ]] || return 1
  out=$(run set bottom-left --dry-run) || return 1
  [[ $out == "dry-run: notification position is already bottom-left; nothing would change" ]] || return 1
  [[ $(run get) == bottom-left && $(cat "$setting") == bottom-left ]] && pos_is left bottom
}
check "set --dry-run: prints the change and writes nothing" dry_run

invalid_set() {
  run set bottom-left >/dev/null
  local rc=0
  run set middle >/dev/null 2>"$work/err" || rc=$?
  (( rc != 0 )) || return 1
  grep -q "invalid notification position 'middle'" "$work/err" || return 1
  rc=0; run set >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run set top-left bottom-left >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run get --dry-run >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run bogus >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run set Bottom-Right >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  [[ $(run get) == bottom-left && $(cat "$setting") == bottom-left ]] && pos_is left bottom
}
check "invalid input: unknown, missing or extra positions and misplaced --dry-run fail and change nothing" invalid_set

check "--help prints the usage" bash -c 'bash "$1" --help | grep -q "set POSITION \[--dry-run\]"' _ "$script"

# ── live reload (mocked) ─────────────────────────────────────────────────────────────────
# A stand-in swaync process: python named "swaync" (prctl), started with or without -c.
fake_pid=''
start_fake() {
  python3 -c 'import ctypes, sys, time
ctypes.CDLL(None).prctl(15, b"swaync", 0, 0, 0)
time.sleep(120)' "$@" &
  fake_pid=$!
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    pgrep -u "$(id -u)" -x swaync >/dev/null && break
    sleep 0.1
  done
}
stop_fake() { [[ -z $fake_pid ]] || kill "$fake_pid" 2>/dev/null; wait "$fake_pid" 2>/dev/null; fake_pid=''; }

reload_when_rendered() {
  start_fake -c "$rendered" -s "$home/.config/swaync/style.css"
  pgrep -u "$(id -u)" -x swaync >/dev/null || return 1
  : > "$mock/log"
  run set top-right >/dev/null || return 1
  sleep 0.3
  stop_fake
  grep -qx 'swaync-client -R' "$mock/log" && ! grep -q -- '--replace' "$mock/log" && pos_is right top
}
check "live reload: a swaync started with the rendered config reloads it (swaync-client -R)" reload_when_rendered

replace_when_plain() {
  start_fake
  pgrep -u "$(id -u)" -x swaync >/dev/null || return 1
  : > "$mock/log"
  run set bottom-center >/dev/null || return 1
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q -- '--replace' "$mock/log" && break; sleep 0.1; done
  stop_fake
  grep -qx "swaync --replace -c $rendered -s $home/.config/swaync/style.css" "$mock/log" \
    && ! grep -q 'swaync-client' "$mock/log" && pos_is center bottom
}
check "live apply: a swaync started without the rendered config is replaced by one started with it" replace_when_plain

# timeout records its arguments, then runs the command as timeout would.
cat > "$work/bin/timeout" <<'MOCK'
#!/usr/bin/env bash
printf 'timeout %s\n' "$*" >> "$MOCK/log"
shift
exec "$@"
MOCK
chmod +x "$work/bin/timeout"

replace_not_timed() {
  start_fake
  pgrep -u "$(id -u)" -x swaync >/dev/null || return 1
  : > "$mock/log"
  run set top-center >/dev/null || return 1
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q -- '--replace' "$mock/log" && break; sleep 0.1; done
  stop_fake
  grep -qx "swaync --replace -c $rendered -s $home/.config/swaync/style.css" "$mock/log" \
    && ! grep -q '^timeout .*swaync --replace' "$mock/log" \
    && ! grep -Eq '(^|[[:space:]])bounded[[:space:]]+swaync[[:space:]]+--replace' "$script"
}
check "live apply: swaync --replace is not wrapped in timeout" replace_not_timed

replace_without_client() {
  mv "$work/bin/swaync-client" "$work/swaync-client.hidden"
  local absent=1
  PATH=$work/bin:/usr/bin:/bin command -v swaync-client >/dev/null && absent=0
  start_fake
  if ! pgrep -u "$(id -u)" -x swaync >/dev/null; then
    mv "$work/swaync-client.hidden" "$work/bin/swaync-client"
    return 1
  fi
  : > "$mock/log"
  local rc=0
  PATH=$work/bin:/usr/bin:/bin run set bottom-right >/dev/null || rc=$?
  for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q -- '--replace' "$mock/log" && break; sleep 0.1; done
  stop_fake
  mv "$work/swaync-client.hidden" "$work/bin/swaync-client"
  (( rc == 0 && absent )) || return 1
  grep -qx "swaync --replace -c $rendered -s $home/.config/swaync/style.css" "$mock/log" \
    && ! grep -q 'swaync-client' "$mock/log" && pos_is right bottom
}
check "live apply: without swaync-client, a swaync started without the rendered config is still replaced" replace_without_client

no_reload_when_stopped() {
  : > "$mock/log"
  run set top-left >/dev/null || return 1
  sleep 0.3
  ! grep -Eq '^(timeout [^ ]+ )?(swaync|swaync-client)( |$)' "$mock/log"
}
check "set: with swaync not running, nothing is reloaded or started" no_reload_when_stopped

# ── rofi menu ────────────────────────────────────────────────────────────────────────────
menu_lists_marks_and_saves() {
  cat > "$work/bin/mock-menu" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" > "$MOCK/menu-args"
cat > "$MOCK/menu-rows"
[[ -n ${MENU_ANSWER:-} ]] || exit 1
printf '%s\n' "$MENU_ANSWER"
MOCK
  chmod +x "$work/bin/mock-menu"
  run set bottom-right >/dev/null || return 1
  : > "$mock/menu-args"
  DEMIARCH_MENU_BIN="$work/bin/mock-menu" MENU_ANSWER=top-left run --anchor northwest >/dev/null || return 1
  grep -q -- '--menu-id notifications --title Notifications --subtitle bottom-right --anchor northwest' "$mock/menu-args" || return 1
  grep -q $'^bottom-right\tbottom-right\t.*\tcurrent$' "$mock/menu-rows" || return 1
  [[ $(wc -l < "$mock/menu-rows") == 6 ]] || return 1
  [[ $(sed -n 4p "$mock/menu-rows") == top-left* ]] || return 1
  [[ $(run get) == top-left ]]
}
check "menu: lists the six positions, marks the current one, anchors to the corner, and saves the choice" menu_lists_marks_and_saves

menu_escape_changes_nothing() {
  DEMIARCH_MENU_BIN="$work/bin/mock-menu" MENU_ANSWER='' run menu >/dev/null || return 1
  [[ $(run get) == top-left ]]
}
check "menu: Escape changes nothing" menu_escape_changes_nothing

wiring() {
  local d
  [[ -x $script && -x $shared/hypr/notifications-settings.py ]] || return 1
  for d in floating tiling; do
    grep -q 'shared/hypr/notifications.sh:hypr/notifications.sh' "$repo/desktops/$d/profile.conf" || return 1
    grep -q 'shared/hypr/notifications-settings.py:hypr/notifications-settings.py' "$repo/desktops/$d/profile.conf" || return 1
  done
  grep -q 'notifications.sh start' "$shared/hypr/autostart.lua" || return 1
  ! grep -q 'hl.exec_cmd("swaync")' "$shared/hypr/autostart.lua" || return 1
  ! grep -qF '${words[0]} == notifications.sh' "$shared/hypr/settings.sh"
}
check "wiring: linked in both profiles, started by autostart, opened as a full GTK3 window from the Settings Hub" wiring

registry_entry() {
  local f=$shared/settings-apps/demiarch-notifications.desktop
  desktop-file-validate "$f" || return 1
  grep -qx 'Name=Notifications' "$f" && grep -qx 'GenericName=Settings' "$f" \
    && grep -qx 'X-demiArch-Action=notifications.sh' "$f" \
    && grep -qxF 'Exec=bash -c "exec ~/.config/hypr/settings.sh launch notifications"' "$f" \
    && ! grep -i '^\(Name\|GenericName\|Comment\|Keywords\)=' "$f" | grep -qi demiarch
}
check "Settings Hub: Notifications entry validates, GenericName=Settings, no demiArch branding (#252)" registry_entry

converge_links_entry() {
  local h=$work/converge-home
  mkdir -p "$h"
  (
    export DEMIARCH_ROOT=$repo HOME=$h XDG_CONFIG_HOME=$h/.config XDG_STATE_HOME=$h/.local/state DEMIARCH_USER=$USER
    # shellcheck source=core/lib/common.sh
    source "$repo/lib/common.sh"
    # shellcheck source=core/lib/desktop.sh
    source "$repo/lib/desktop.sh"
    desktop_link_settings_apps
  ) >/dev/null 2>&1 || return 1
  [[ -L $h/.local/share/applications/demiarch-notifications.desktop ]]
}
check "converge links the Notifications entry into the app launcher" converge_links_entry

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
