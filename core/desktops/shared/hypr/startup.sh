#!/usr/bin/env bash
# Startup manager: what Hyprland launches when the session starts, which workspace each item
# opens on, which workspace the session starts on, and how many workspaces are displayed by
# default (demiArch #162, split into Startup apps and Startup commands in #205). Opened from
# the dA Settings Hub (settings.sh). The window is the
# native GTK3 app startup-settings.py; this script keeps the saved settings and command line.
#
#   startup.sh                     the Startup settings window
#   startup.sh settings            the Startup settings window
#   startup.sh status              print workspace options, every startup item and last action
#   startup.sh list                items as ID<TAB>on|off<TAB>WORKSPACE<TAB>NAME<TAB>COMMAND
#   startup.sh add NAME COMMAND [WORKSPACE]
#                                  add a startup command (WORKSPACE is 1-10 or current;
#                                  default current)
#   startup.sh apps                installed applications for Startup apps, as
#                                  DESKTOP-ID<TAB>NAME<TAB>COMMAND
#   startup.sh add-app DESKTOP-ID [WORKSPACE]
#                                  add a startup app from its installed .desktop entry; the
#                                  name and launch command come from the entry
#   startup.sh edit ID NAME COMMAND
#                                  change the name and command of a startup command
#   startup.sh items               the saved items as a JSON array (kind is app or command)
#   startup.sh remove ID           drop an item
#   startup.sh enable ID           launch this item at the next login
#   startup.sh disable ID          keep the item, but do not launch it
#   startup.sh workspace ID N|current
#                                  set the workspace the item opens on
#   startup.sh wait-on-login ID on|off
#                                  whether the login loading screen waits for a startup app
#   startup.sh start-workspace [N] get or set the workspace the session starts on (1-10; default 3)
#   startup.sh workspace-count [N] get or set how many workspaces show by default (1-10; default 5)
#   startup.sh apply [--dry-run|--login]
#                                  launch enabled items. --dry-run prints the plan and
#                                  changes no state; --login skips updating last-action
#   startup.sh last                the last action, as saved after each change
#   startup.sh reset               reset the list and workspace options to defaults
#   startup.sh get ID              one item as JSON
#
# Settings live in ~/.config/demiarch/startup.json. The last action is written to
# ~/.local/state/demiarch/startup-last. Session pieces (loading screen, bar, notifications,
# wallpaper, and so on) stay in autostart.lua; this list is the user-facing startup apps.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
config=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/startup.json
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
last_file=$state/startup-last
default_start_workspace=3
default_workspace_count=5

die() { echo "startup.sh: $*" >&2; exit 1; }

need_jq() { command -v jq >/dev/null || die "jq is needed"; }

# lua_quote STRING: a Lua double-quoted string for hyprctl dispatch.
lua_quote() {
  python3 -c 'import sys
s = sys.argv[1]
print("\"" + s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n") + "\"")' "$1"
}

valid_id() { [[ ${1:-} =~ ^[a-z0-9][a-z0-9-]*$ ]]; }

valid_workspace_num() {
  local w=${1:-}
  [[ $w =~ ^[0-9]+$ ]] && (( w >= 1 && w <= 10 ))
}

valid_workspace() {
  local w=${1:-}
  [[ $w == current ]] && return 0
  valid_workspace_num "$w"
}

valid_command() {
  local c=${1:-}
  [[ -n $c ]] || return 1
  [[ $c != *$'\n'* && $c != *$'\r'* ]]
}

# read_int_option KEY DEFAULT: read an integer 1..10 from startup.json, or DEFAULT.
read_int_option() {
  local key=$1 fallback=$2 val=""
  if [[ -f $config ]]; then
    val=$(jq -r --arg k "$key"       'if type == "object" and (.[$k] | type) == "number" then .[$k] else empty end'       "$config" 2>/dev/null || true)
  fi
  if valid_workspace_num "$val"; then
    printf '%s' "$val"
  else
    printf '%s' "$fallback"
  fi
}

get_start_workspace() {
  need_jq
  read_int_option start_workspace "$default_start_workspace"
}

get_workspace_count() {
  need_jq
  read_int_option workspace_count "$default_workspace_count"
}

# items_json: the saved list, or [] when nothing is saved yet.
items_json() {
  if [[ -f $config ]]; then
    jq -c 'if type == "object" and (.items | type) == "array" then .items else [] end' "$config" 2>/dev/null       || printf '[]'
  else
    printf '[]'
  fi
}

write_config() {
  local start_ws=$1 ws_count=$2 json=$3 tmp
  mkdir -p "$(dirname "$config")" || die "cannot create $(dirname "$config")"
  tmp=$(mktemp "$config.XXXXXX") || die "cannot write $config"
  jq -c --argjson start_ws "$start_ws" --argjson ws_count "$ws_count" --argjson items "$json"     '{start_workspace: $start_ws, workspace_count: $ws_count, items: $items}' <<< '{}' > "$tmp"     || { rm -f "$tmp"; die "cannot write $config"; }
  mv -f "$tmp" "$config"
}

write_items() {
  write_config "$(get_start_workspace)" "$(get_workspace_count)" "$1"
}

# reload_workspaces: refresh Hyprland persistent rules and the bar when running live.
# demiarch-bar reloads its workspace count on restart; a session still on Waybar is
# replaced by demiarch-bar through "bar.sh restart".
reload_workspaces() {
  if [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null 2>&1; then
    hyprctl reload >/dev/null 2>&1 || true
  fi
  if [[ -x $here/bar.sh ]] && { pgrep -f -u "$(id -u)" 'demiarch-bar\.py run' >/dev/null 2>&1 || pgrep -x -u "$(id -u)" waybar >/dev/null 2>&1; }; then
    "$here/bar.sh" restart >/dev/null 2>&1 || true
  fi
}

log_last() {
  mkdir -p "$state" || return 0
  printf '%s\n' "$*" > "$last_file"
}

item_exists() {
  local id=$1
  jq -e --arg id "$id" 'map(.id == $id) | any' <<< "$(items_json)" >/dev/null
}

item_field() {
  local id=$1 field=$2
  jq -r --arg id "$id" --arg field "$field" '.[] | select(.id == $id) | .[$field] // empty' <<< "$(items_json)"
}

slug_for() {
  local name=$1 slug n=2 base
  slug=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9]\+/-/g; s/^-//; s/-$//')
  [[ -n $slug ]] || slug=item
  base=$slug
  while item_exists "$slug"; do
    slug=$base-$n
    n=$(( n + 1 ))
  done
  printf '%s' "$slug"
}

# items_normalized: the saved items as JSON, with kind (app or command) on every item.
# Items saved before the Startup apps / Startup commands split have no kind; they are commands.
items_normalized() {
  jq -c '[.[] | .kind = (if .kind == "app" then "app" else "command" end)
              | .wait_on_login = (if .kind == "app" then (.wait_on_login != false) else false end)]' <<< "$(items_json)"
}

items_command() {
  need_jq
  items_normalized
  printf '\n'
}

item_kind() {
  jq -r --arg id "$1" '.[] | select(.id == $id) | if .kind == "app" then "app" else "command" end' \
    <<< "$(items_json)"
}

list_apps() {
  command -v python3 >/dev/null || die "python3 is needed to list installed applications"
  python3 "$here/startup-settings.py" --apps
}

add_app() {
  local desktop=${1:-} workspace=${2:-current} line app_id name command id json
  need_jq
  [[ -n $desktop ]] || die "add-app needs the desktop id of an installed application"
  valid_workspace "$workspace" || die "workspace must be current or a number from 1 to 10"
  command -v python3 >/dev/null || die "python3 is needed to read installed applications"
  line=$(python3 "$here/startup-settings.py" --app "$desktop" 2>/dev/null) \
    || die "there is no installed application called $desktop (see startup.sh apps)"
  IFS=$'\t' read -r app_id name command <<< "$line"
  [[ -n $app_id && -n $command ]] || die "there is no installed application called $desktop"
  if jq -e --arg d "$app_id" 'map(.kind == "app" and .desktop == $d) | any' \
      <<< "$(items_json)" >/dev/null; then
    die "$name is already a startup app"
  fi
  valid_command "$command" || die "the launch command of $app_id cannot be used"
  id=$(slug_for "$name")
  json=$(jq -c --arg id "$id" --arg name "$name" --arg command "$command" \
    --arg workspace "$workspace" --arg desktop "$app_id" \
    '. + [{id: $id, name: $name, command: $command, enabled: true, workspace: $workspace, kind: "app", desktop: $desktop, wait_on_login: true}]' \
    <<< "$(items_json)")
  write_items "$json"
  log_last "add-app $id $name ($app_id) on workspace $workspace"
  printf '%s\n' "$id"
}

edit_item() {
  local id=${1:-} name=${2:-} command=${3:-} json
  need_jq
  valid_id "$id" || die "edit needs an item id"
  item_exists "$id" || die "there is no startup item called $id"
  [[ $(item_kind "$id") == command ]] \
    || die "$id is a startup app; its command comes from its .desktop entry"
  [[ -n $name ]] || die "edit needs a name and a command"
  valid_command "$command" || die "edit needs a command with no line breaks"
  json=$(jq -c --arg id "$id" --arg name "$name" --arg command "$command" \
    'map(if .id == $id then .name = $name | .command = $command | .kind = "command" else . end)' \
    <<< "$(items_json)")
  write_items "$json"
  log_last "edit $id $name ($command)"
}

# ─────────────────────────────────────────────────────────────────────────── commands ──
status() {
  local id enabled workspace name command last
  need_jq
  printf 'start_workspace: %s\n' "$(get_start_workspace)"
  printf 'workspace_count: %s\n' "$(get_workspace_count)"
  if [[ $(jq 'length' <<< "$(items_json)") == 0 ]]; then
    printf 'items: none\n'
  else
    printf 'items:\n'
    while IFS=$'\t' read -r id enabled workspace name command; do
      [[ -n $id ]] || continue
      printf '  %s: %s  workspace %s  %s  %s\n' "$id" "$enabled" "$workspace" "$name" "$command"
    done < <(list_items)
  fi
  last=$(last_action)
  printf 'last: %s\n' "${last:-none}"
}

list_items() {
  need_jq
  jq -r '.[] | [.id, (if .enabled then "on" else "off" end), .workspace, .name, .command] | @tsv'     <<< "$(items_json)"
}

add_item() {
  local name=${1:-} command=${2:-} workspace=${3:-current} id json
  need_jq
  [[ -n $name ]] || die "add needs a name and a command"
  valid_command "$command" || die "add needs a command with no line breaks"
  valid_workspace "$workspace" || die "workspace must be current or a number from 1 to 10"
  id=$(slug_for "$name")
  json=$(jq -c --arg id "$id" --arg name "$name" --arg command "$command" --arg workspace "$workspace"     '. + [{id: $id, name: $name, command: $command, enabled: true, workspace: $workspace, kind: "command"}]'     <<< "$(items_json)")
  write_items "$json"
  log_last "add $id $name ($command) on workspace $workspace"
  printf '%s\n' "$id"
}

remove_item() {
  local id=${1:-} json
  need_jq
  valid_id "$id" || die "remove needs an item id"
  item_exists "$id" || die "there is no startup item called $id"
  json=$(jq -c --arg id "$id" 'map(select(.id != $id))' <<< "$(items_json)")
  write_items "$json"
  log_last "remove $id"
}

set_enabled() {
  local id=${1:-} on=$2 json
  need_jq
  valid_id "$id" || die "enable and disable need an item id"
  item_exists "$id" || die "there is no startup item called $id"
  json=$(jq -c --arg id "$id" --argjson on "$on"     'map(if .id == $id then .enabled = $on else . end)' <<< "$(items_json)")
  write_items "$json"
  if [[ $on == true ]]; then log_last "enable $id"; else log_last "disable $id"; fi
}

set_workspace() {
  local id=${1:-} workspace=${2:-} json
  need_jq
  valid_id "$id" || die "workspace needs an item id"
  item_exists "$id" || die "there is no startup item called $id"
  valid_workspace "$workspace" || die "workspace must be current or a number from 1 to 10"
  json=$(jq -c --arg id "$id" --arg workspace "$workspace"     'map(if .id == $id then .workspace = $workspace else . end)' <<< "$(items_json)")
  write_items "$json"
  log_last "workspace $id $workspace"
}

set_wait_on_login() {
  local id=${1:-} mode=${2:-} wait label json
  need_jq
  valid_id "$id" || die "wait-on-login needs an item id"
  item_exists "$id" || die "there is no startup item called $id"
  [[ $(item_kind "$id") == app ]] \
    || die "$id is a startup command; only startup apps can wait on login"
  case $mode in
    on|true)   wait=true; label=on ;;
    off|false) wait=false; label=off ;;
    *) die "wait-on-login must be on or off" ;;
  esac
  json=$(jq -c --arg id "$id" --argjson wait "$wait" \
    'map(if .id == $id then .wait_on_login = $wait else . end)' <<< "$(items_json)")
  write_items "$json"
  log_last "wait-on-login $id $label"
}

start_workspace_cmd() {
  local ws=${1:-}
  need_jq
  if [[ -z $ws ]]; then
    printf '%s\n' "$(get_start_workspace)"
    return 0
  fi
  valid_workspace_num "$ws" || die "start-workspace must be a number from 1 to 10"
  write_config "$ws" "$(get_workspace_count)" "$(items_json)"
  log_last "start-workspace $ws"
}

workspace_count_cmd() {
  local count=${1:-}
  need_jq
  if [[ -z $count ]]; then
    printf '%s\n' "$(get_workspace_count)"
    return 0
  fi
  valid_workspace_num "$count" || die "workspace-count must be a number from 1 to 10"
  write_config "$(get_start_workspace)" "$count" "$(items_json)"
  reload_workspaces
  log_last "workspace-count $count"
}

# launch_one COMMAND WORKSPACE [NONCE]: start COMMAND, on WORKSPACE when one is chosen.
# silent keeps the session on the workspace it already started on.
# Hyprland's exec workspace rule follows only the process it started, so an app that opens its
# window from a child process (a wrapper script, a splash or updater, Electron) misses it and
# opens on the active workspace (#242). With NONCE, the command runs with
# DEMIARCH_STARTUP_PLACE=<workspace>:<nonce> in its environment. Child processes inherit it, and
# place_windows moves the windows of processes that carry this nonce.
launch_one() {
  local cmd=$1 workspace=$2 nonce=${3:-} quoted dispatch
  if [[ $workspace != current && -n $nonce ]]; then
    # env runs the command itself, so the process Hyprland starts stays the same one.
    cmd="env DEMIARCH_STARTUP_PLACE=$workspace:$nonce $cmd"
  fi
  quoted=$(lua_quote "$cmd") || die "cannot quote the command"
  if [[ $workspace == current ]]; then
    dispatch="hl.dsp.exec_cmd($quoted)"
  else
    dispatch="hl.dsp.exec_cmd($quoted, { workspace = \"$workspace silent\" })"
  fi
  hyprctl dispatch "$dispatch" >/dev/null
}

# client_addresses: the addresses of the windows open now, one per line.
client_addresses() {
  hyprctl clients -j 2>/dev/null | jq -r '.[] | .address // empty' 2>/dev/null || true
}

# marked_workspace PID NONCE: the workspace in PID's DEMIARCH_STARTUP_PLACE=<workspace>:<nonce>
# marker, when the marker carries NONCE. Fails when the process has no such marker.
marked_workspace() {
  local pid=$1 nonce=$2 entry value ws
  [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/environ ]] || return 1
  while IFS= read -r -d '' entry; do
    [[ $entry == DEMIARCH_STARTUP_PLACE=* ]] || continue
    value=${entry#DEMIARCH_STARTUP_PLACE=}
    ws=${value%%:*}
    [[ ${value#*:} == "$nonce" ]] && valid_workspace_num "$ws" && { printf '%s' "$ws"; return 0; }
  done < "/proc/$pid/environ" 2>/dev/null
  return 1
}

# place_windows NONCE BEFORE: for a while after startup items launch, move each new window whose
# process carries this launch's marker onto the marker's workspace, without switching to it.
# Windows open before the launch, and windows without the marker, are left alone. Each window is
# placed at most once, so moving it afterwards sticks. The watch ends after
# DEMIARCH_STARTUP_PLACE_SECONDS (default 120), so windows the apps open later are not moved.
place_windows() {
  local nonce=$1 before=$2 seconds=${DEMIARCH_STARTUP_PLACE_SECONDS:-120}
  local deadline clients address pid ws current seen placed=$'\n'
  [[ $nonce =~ ^[0-9]+$ ]] || return 0
  [[ $seconds =~ ^[0-9]+$ ]] || seconds=120
  command -v hyprctl >/dev/null && command -v jq >/dev/null || return 0
  seen=$'\n'$before$'\n'
  deadline=$(( SECONDS + seconds ))
  while :; do
    clients=$(hyprctl clients -j 2>/dev/null) || clients='[]'
    while IFS=$'\t' read -r address pid current; do
      [[ $address =~ ^0x[0-9a-fA-F]+$ ]] || continue
      [[ $seen == *$'\n'"$address"$'\n'* || $placed == *$'\n'"$address"$'\n'* ]] && continue
      ws=$(marked_workspace "$pid" "$nonce") || continue
      placed+="$address"$'\n'
      [[ $current == "$ws" ]] && continue
      hyprctl dispatch "hl.dsp.window.move({ window = \"address:$address\", workspace = \"$ws\", follow = false })" >/dev/null 2>&1 || true
    done < <(jq -r '.[] | [.address // "", .pid // 0, (.workspace.id // "")] | @tsv' <<< "$clients" 2>/dev/null)
    (( SECONDS < deadline )) || break
    sleep 0.5
  done
}

# ───────────────────────────────────────────────────────── login theme readiness (#243) ──
# autostart.lua starts "startup.sh apply --login" alongside "systemctl --user import-environment",
# the gsettings dark theme, and the desktop portal. An app that follows the system theme (Electron
# apps, for one) reads it from org.freedesktop.portal.Desktop when it starts, so one launched
# before the portal is up, or before the portal sees prefer-dark, can open in light mode.
# wait_for_login_theme waits, for at most DEMIARCH_STARTUP_READY_TIMEOUT seconds (default 5), until:
#   - the systemd user environment has WAYLAND_DISPLAY (import-environment has run),
#   - gsettings color-scheme is prefer-dark,
#   - org.freedesktop.portal.Desktop answers, and its appearance color-scheme is prefer dark (1).
# A check whose tool is missing is skipped. When the time is up the items launch anyway, so a
# missing portal or theme setting never keeps startup apps from launching.
login_ready_timeout=${DEMIARCH_STARTUP_READY_TIMEOUT:-5}

environment_imported() {
  local env
  command -v systemctl >/dev/null 2>&1 || return 0
  env=$(systemctl --user show-environment 2>/dev/null) || return 1
  grep -q '^WAYLAND_DISPLAY=.' <<< "$env"
}

dark_theme_set() {
  local scheme
  command -v gsettings >/dev/null 2>&1 || return 0
  scheme=$(gsettings get org.gnome.desktop.interface color-scheme 2>/dev/null) || return 0
  scheme=${scheme//\'/}
  [[ $scheme == prefer-dark ]]
}

# portal_reports_dark: the portal answers the appearance color-scheme read (which also starts it
# when it is D-Bus activated) with 1, prefer dark.
portal_reports_dark() {
  local reply
  command -v busctl >/dev/null 2>&1 || return 0
  reply=$(busctl --user call org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop \
    org.freedesktop.portal.Settings Read ss org.freedesktop.appearance color-scheme 2>/dev/null) || return 1
  [[ $reply =~ (^|[^0-9])1[[:space:]]*$ ]]
}

login_theme_ready() {
  environment_imported && dark_theme_set && portal_reports_dark
}

wait_for_login_theme() {
  local i
  [[ $login_ready_timeout =~ ^[0-9]+$ ]] || login_ready_timeout=5
  for (( i = 0; i < login_ready_timeout * 10; i++ )); do
    login_theme_ready && return 0
    sleep 0.1
  done
  login_theme_ready
}

apply_items() {
  local dry=0 login=0 arg id enabled workspace name cmd plan=()
  need_jq
  for arg in "$@"; do
    case $arg in
      --dry-run) dry=1 ;;
      --login)   login=1 ;;
      "")        ;;
      *)         die "apply: unknown option $arg (--dry-run, --login)" ;;
    esac
  done
  while IFS=$'\t' read -r id enabled workspace name cmd; do
    [[ -n $id ]] || continue
    [[ $enabled == on ]] || continue
    plan+=("$id	$workspace	$cmd")
  done < <(list_items)

  if (( dry )); then
    if (( ${#plan[@]} == 0 )); then
      printf 'dry-run: nothing to launch\n'
    else
      printf 'dry-run:\n'
      local row
      for row in "${plan[@]}"; do
        IFS=$'\t' read -r id workspace cmd <<< "$row"
        printf '  %s on workspace %s: %s\n' "$id" "$workspace" "$cmd"
      done
    fi
    return 0
  fi

  command -v hyprctl >/dev/null || die "hyprctl is needed to launch startup items"
  # At login, launch only once the imported environment, the dark theme and the portal are
  # ready, so system-themed apps open in dark mode (#243). Nothing to launch means no wait.
  if (( login )) && (( ${#plan[@]} > 0 )); then
    wait_for_login_theme
  fi
  local row launched=0 nonce='' before=''
  # Items on a chosen workspace get a marker, and a short-lived watcher places the windows of
  # apps whose child processes open them (#242). The windows open beforehand are noted first.
  for row in "${plan[@]}"; do
    IFS=$'	' read -r id workspace cmd <<< "$row"
    if [[ $workspace != current ]]; then
      nonce=$$
      before=$(client_addresses)
      break
    fi
  done
  for row in "${plan[@]}"; do
    IFS=$'	' read -r id workspace cmd <<< "$row"
    if launch_one "$cmd" "$workspace" "$nonce"; then
      launched=$(( launched + 1 ))
    fi
  done
  if [[ -n $nonce ]]; then
    nohup bash "$here/startup.sh" place-windows "$nonce" "$before" >/dev/null 2>&1 &
  fi
  if (( ! login )); then
    log_last "apply ($launched items)"
  fi
}

reset_items() {
  need_jq
  rm -f "$config"
  reload_workspaces
  log_last "reset"
}

get_item() {
  local id=${1:-}
  need_jq
  valid_id "$id" || die "get needs an item id"
  item_exists "$id" || die "there is no startup item called $id"
  jq -c --arg id "$id" '.[] | select(.id == $id)' <<< "$(items_json)"
}

last_action() {
  if [[ -f $last_file ]]; then cat "$last_file"; else printf 'none\n'; fi
}

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/startup-settings.py ]]; then
    exec python3 "$here/startup-settings.py"
  fi
  die "python3 or startup-settings.py is missing, so the Startup settings window cannot open"
}

usage() { sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; }

case ${1:-settings} in
  settings|"")      settings_window ;;
  status)           status ;;
  list)             list_items ;;
  add)              add_item "${2:-}" "${3:-}" "${4:-current}" ;;
  apps)             list_apps ;;
  add-app)          add_app "${2:-}" "${3:-current}" ;;
  edit)             edit_item "${2:-}" "${3:-}" "${4:-}" ;;
  items)            items_command ;;
  remove)           remove_item "${2:-}" ;;
  enable)           set_enabled "${2:-}" true ;;
  disable)          set_enabled "${2:-}" false ;;
  workspace)        set_workspace "${2:-}" "${3:-}" ;;
  wait-on-login)    set_wait_on_login "${2:-}" "${3:-}" ;;
  start-workspace)  start_workspace_cmd "${2:-}" ;;
  workspace-count)  workspace_count_cmd "${2:-}" ;;
  apply)            shift; apply_items "$@" ;;
  place-windows)    place_windows "${2:-}" "${3:-}" ;;
  last)             last_action ;;
  reset)            reset_items ;;
  get)              get_item "${2:-}" ;;
  -h|--help)        usage; exit 0 ;;
  *) echo "startup.sh: unknown command $1 (settings, status, list, add, remove, enable, disable, workspace, wait-on-login, start-workspace, workspace-count, apply, last, reset, get, apps, add-app, edit, items)" >&2; exit 1 ;;
esac
