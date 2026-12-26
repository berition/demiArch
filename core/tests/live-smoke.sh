#!/usr/bin/env bash
# Live desktop smoke test for a running Hyprland session (a real login, a QEMU VM, or Hyprland
# started with WLR_BACKENDS=headless). Read-only: it asks each component for its status or a
# dry run, opens no menus, and never changes user config. See docs/automated-live-testing.md.
#
#   core/tests/live-smoke.sh                       run the checks in the current session
#   core/tests/live-smoke.sh --dry-run             list the checks and verify the scripts exist
#   core/tests/live-smoke.sh --filter PATTERN      only checks whose name matches PATTERN
#   core/tests/live-smoke.sh --json                one JSON object with every result
#   core/tests/live-smoke.sh --screenshots-dir DIR
#   core/tests/live-smoke.sh --no-screenshots
#
# Each check prints "PASS name: detail", "FAIL name: detail" or "SKIP name: detail", then
# "Passed: X, Failed: Y, Skipped: Z, Total: N". Exit 0 when nothing failed, 1 otherwise
# (also when --filter matches nothing).
#
# DEMIARCH_HYPR_DIR  the Hyprland scripts to test (default: ~/.config/hypr when it holds all
#                    of them, otherwise this checkout's core/desktops/shared/hypr)
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_hypr=$(cd "$tests_directory/../desktops/shared/hypr" && pwd)

usage() {
  cat <<'EOF'
Usage: core/tests/live-smoke.sh [OPTIONS]

Smoke-tests a live Hyprland session: demiarch-bar, the native GTK3 menus and app launcher,
Windows and Notifications settings, Startup Manager, the GTK3 Updater and login readiness.
Read-only: status and dry-run commands only, no menus are opened, no config is changed.

  --dry-run               print the planned checks and verify the scripts and commands
                          exist; needs no compositor and changes nothing
  --screenshots-dir DIR   where grim saves screenshots (default: a timestamped directory
                          under ${XDG_STATE_HOME:-$HOME/.local/state}/demiarch/live-smoke/)
  --no-screenshots        do not take screenshots
  --filter PATTERN        run only checks whose name matches PATTERN: a substring, or a
                          glob when PATTERN contains *, ? or [
  --json                  print the results as one JSON object instead of text lines
  -h, --help              show this help

Checks: session, scripts, bar-status, bar-geometry, launcher, settings-menu, power-menu,
windows, notifications, startup, updater, loading, screenshot.

Exit 0 when no check failed (SKIP is not a failure), 1 otherwise.
EOF
}

die() { echo "live-smoke.sh: $*" >&2; exit 1; }

dry_run=0
json=0
screenshots=1
shots_dir=''
filter=''
filter_given=0
while (( $# )); do
  case $1 in
    --dry-run) dry_run=1 ;;
    --json) json=1 ;;
    --no-screenshots) screenshots=0 ;;
    --screenshots-dir)
      (( $# >= 2 )) || die "--screenshots-dir needs a directory"
      shots_dir=$2; shift ;;
    --screenshots-dir=*) shots_dir=${1#--screenshots-dir=} ;;
    --filter)
      (( $# >= 2 )) || die "--filter needs a pattern"
      filter=$2; filter_given=1; shift ;;
    --filter=*) filter=${1#--filter=}; filter_given=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option $1" ;;
  esac
  shift
done

# The scripts and commands each check relies on.
required_scripts=(bar.sh launcher.sh settings.sh power.sh demiarch_menu.py app-launcher.py
                  windows.sh notifications.sh startup.sh demiarch-updater.py loading.sh)

has_all_scripts() {
  local s
  for s in "${required_scripts[@]}"; do
    [[ -r $1/$s ]] || return 1
  done
}

config_hypr=${XDG_CONFIG_HOME:-$HOME/.config}/hypr
if [[ -n ${DEMIARCH_HYPR_DIR:-} ]]; then
  hypr=$DEMIARCH_HYPR_DIR
elif has_all_scripts "$config_hypr"; then
  hypr=$config_hypr
else
  hypr=$repo_hypr
fi

matches() {
  local name=$1
  (( filter_given )) || return 0
  # The unquoted right-hand side is the glob match.
  # shellcheck disable=SC2053
  case $filter in
    *'*'*|*'?'*|*'['*) [[ $name == $filter ]] ;;
    *) [[ $name == *"$filter"* ]] ;;
  esac
}

# name|script it needs (for --dry-run)|planned command
plan=(
  "session|hyprctl|hyprctl -j monitors answers in a Hyprland session"
  "scripts||every component script and bash, python3, jq are present"
  "bar-status|bar.sh|bar.sh status --json"
  "bar-geometry|bar.sh|bar.sh geometry --json"
  "launcher|launcher.sh|launcher.sh running"
  "settings-menu|settings.sh|settings.sh --dry-run --json; settings.sh status --json"
  "power-menu|power.sh|power.sh --dry-run --json; power.sh status --json"
  "windows|windows.sh|windows.sh status; windows.sh --dry-run --json"
  "notifications|notifications.sh|notifications.sh status; notifications.sh --dry-run --json"
  "startup|startup.sh|startup.sh status; startup.sh apply --dry-run"
  "updater|demiarch-updater.py|demiarch-updater.py --dry-run --json"
  "loading|loading.sh|login readiness: wallpaper, bar and swaync, tray, plugins"
  "screenshot|grim|grim screenshot of the desktop"
)

results=()   # "STATUS<TAB>name<TAB>detail"
record() { results+=("$1"$'	'"$2"$'	'"${3:-}"); }

work=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-live-smoke.XXXXXX") || die "cannot create a temporary directory"
trap 'rm -rf "$work"' EXIT

# run_cmd LOG CMD...: run with a timeout, output to LOG. Returns the exit status.
run_cmd() {
  local log=$1
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout 30 "$@" > "$log" 2>&1
  else
    "$@" > "$log" 2>&1
  fi
}

oneline() { tr '\n\t' '  ' < "$1" | sed 's/  */ /g; s/^ //; s/ $//' | cut -c1-160; }

# step LABEL LOG CMD...: run one command; on failure set step_error and return 1.
step_error=''
step() {
  local label=$1 log=$2 rc=0
  shift 2
  run_cmd "$log" "$@" || rc=$?
  if (( rc != 0 )); then
    step_error="$label exit $rc: $(oneline "$log")"
    return 1
  fi
}

have_session() {
  command -v hyprctl >/dev/null 2>&1 || return 1
  [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] || return 1
  hyprctl -j monitors > /dev/null 2>&1
}

check_session() {
  if have_session; then
    record PASS session "Hyprland session is responding"
  else
    record FAIL session "no Hyprland session (hyprctl or HYPRLAND_INSTANCE_SIGNATURE missing)"
  fi
}

check_scripts() {
  local missing=() s
  for s in "${required_scripts[@]}"; do
    [[ -r $hypr/$s ]] || missing+=("$s")
  done
  for s in bash python3 jq; do
    command -v "$s" >/dev/null 2>&1 || missing+=("$s")
  done
  if (( ${#missing[@]} )); then
    record FAIL scripts "missing: ${missing[*]}"
  else
    record PASS scripts "all present in $hypr"
  fi
}

check_bar_status() {
  local log=$work/bar-status.log
  if ! step "bar.sh status --json" "$log" bash "$hypr/bar.sh" status --json; then
    record FAIL bar-status "$step_error"
  elif ! jq -e . "$log" > /dev/null 2>&1; then
    record FAIL bar-status "status --json did not print JSON"
  elif jq -e '.running == true' "$log" > /dev/null 2>&1; then
    record PASS bar-status "demiarch-bar running, visible=$(jq -r '.visible' "$log")"
  else
    record FAIL bar-status "demiarch-bar is not running"
  fi
}

check_bar_geometry() {
  local log=$work/bar-geometry.log
  if ! step "bar.sh geometry --json" "$log" bash "$hypr/bar.sh" geometry --json; then
    record FAIL bar-geometry "$step_error"
  elif jq -e . "$log" > /dev/null 2>&1; then
    record PASS bar-geometry "$(jq -r '"windows: \(.windows // {} | length), workspaces: \(.workspaces // {} | length)"' "$log")"
  else
    record FAIL bar-geometry "geometry --json did not print JSON"
  fi
}

check_launcher() {
  local log=$work/launcher.log rc=0
  bash "$hypr/launcher.sh" running > "$log" 2>&1 || rc=$?
  case $rc in
    0) record PASS launcher "launcher.sh running works (drawer open)" ;;
    1) record PASS launcher "launcher.sh running works (drawer closed)" ;;
    *) record FAIL launcher "launcher.sh running exit $rc: $(oneline "$log")" ;;
  esac
}

# two_steps NAME LABEL1 CMD1... -- LABEL2 CMD2...
pair_check() {
  local name=$1 label1=$2
  shift 2
  local cmd1=() cmd2=() label2='' in2=0 a
  for a in "$@"; do
    if [[ $a == -- ]]; then in2=1; continue; fi
    if (( in2 )); then
      if [[ -z $label2 ]]; then label2=$a; else cmd2+=("$a"); fi
    else
      cmd1+=("$a")
    fi
  done
  if ! step "$label1" "$work/$name.1.log" "${cmd1[@]}"; then
    record FAIL "$name" "$step_error"; return
  fi
  if ! step "$label2" "$work/$name.2.log" "${cmd2[@]}"; then
    record FAIL "$name" "$step_error"; return
  fi
  record PASS "$name" "$label1: $(oneline "$work/$name.1.log" | cut -c1-70)"
}

check_settings_menu() {
  pair_check settings-menu "settings.sh --dry-run --json" bash "$hypr/settings.sh" --dry-run --json \
    -- "settings.sh status --json" bash "$hypr/settings.sh" status --json
}
check_power_menu() {
  pair_check power-menu "power.sh --dry-run --json" bash "$hypr/power.sh" --dry-run --json \
    -- "power.sh status --json" bash "$hypr/power.sh" status --json
}
check_windows() {
  pair_check windows "windows.sh status" bash "$hypr/windows.sh" status \
    -- "windows.sh --dry-run --json" bash "$hypr/windows.sh" --dry-run --json
}
check_notifications() {
  pair_check notifications "notifications.sh status" bash "$hypr/notifications.sh" status \
    -- "notifications.sh --dry-run --json" bash "$hypr/notifications.sh" --dry-run --json
}
check_startup() {
  pair_check startup "startup.sh status" bash "$hypr/startup.sh" status \
    -- "startup.sh apply --dry-run" bash "$hypr/startup.sh" apply --dry-run
}

check_updater() {
  local log=$work/updater.log
  if ! step "demiarch-updater.py --dry-run --json" "$log" python3 "$hypr/demiarch-updater.py" --dry-run --json; then
    record FAIL updater "$step_error"
  elif jq -e . "$log" > /dev/null 2>&1; then
    record PASS updater "$(jq -r '.channel_line // "dry-run JSON"' "$log" | cut -c1-160)"
  else
    record FAIL updater "--dry-run --json did not print JSON"
  fi
}

# loading: the readiness conditions loading.sh waits for at login. loading.sh has no status
# command, so the same conditions are read here without starting the loading screen.
uid=$(id -u)
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
ready_part() {  # NAME COMMAND...: "NAME=yes" or "NAME=no"
  if "${@:2}" > /dev/null 2>&1; then printf '%s=yes' "$1"; else printf '%s=no' "$1"; fi
}
wallpaper_up() { pgrep -u "$uid" -x swaybg > /dev/null || pgrep -u "$uid" -x mpvpaper > /dev/null; }
bar_up() {
  { pgrep -u "$uid" -f 'demiarch-bar\.py run' > /dev/null || pgrep -u "$uid" -x waybar > /dev/null; } &&
    pgrep -u "$uid" -x swaync > /dev/null
}
tray_up() { busctl --user list 2>/dev/null | grep -q 'org.kde.StatusNotifierWatcher'; }
plugins_up() {
  [[ -f $state/plugins-built && ! -f $state/plugins-skip ]] || return 0
  hyprctl plugin list 2>/dev/null | grep -qiE 'hyprfocus|borders-plus-plus|dynamic.cursors'
}
check_loading() {
  local parts disabled=''
  parts="$(ready_part wallpaper wallpaper_up) $(ready_part bar+swaync bar_up)"
  parts+=" $(ready_part tray tray_up) $(ready_part plugins plugins_up)"
  [[ -f ${XDG_CONFIG_HOME:-$HOME/.config}/hypr/loading.disable ]] && disabled=', loading screen off'
  if [[ $parts != *=no* ]]; then
    record PASS loading "$parts$disabled"
  else
    record FAIL loading "$parts$disabled"
  fi
}

check_screenshot() {
  local stamp file
  if (( ! screenshots )); then
    record SKIP screenshot "--no-screenshots"; return
  fi
  if ! command -v grim > /dev/null 2>&1; then
    record SKIP screenshot "grim is not installed"; return
  fi
  if [[ -z ${WAYLAND_DISPLAY:-} ]]; then
    record SKIP screenshot "no Wayland display (WAYLAND_DISPLAY is unset)"; return
  fi
  stamp=$(date +%Y%m%d-%H%M%S)
  [[ -n $shots_dir ]] || shots_dir=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch/live-smoke/$stamp
  if ! mkdir -p "$shots_dir"; then
    record FAIL screenshot "cannot create $shots_dir"; return
  fi
  file=$shots_dir/$stamp-desktop.png
  if grim "$file" > "$work/grim.log" 2>&1 && [[ -s $file ]]; then
    record PASS screenshot "$file"
  else
    record FAIL screenshot "grim failed: $(oneline "$work/grim.log")"
  fi
}

selected=()
for entry in "${plan[@]}"; do
  name=${entry%%|*}
  matches "$name" && selected+=("$entry")
done
if (( ${#selected[@]} == 0 )); then
  echo "live-smoke.sh: --filter '$filter' matched no checks" >&2
  exit 1
fi

for entry in "${selected[@]}"; do
  IFS='|' read -r name script planned <<< "$entry"
  if (( dry_run )); then
    if [[ $name == screenshot ]]; then
      record SKIP screenshot "dry-run: no screenshots"
    elif [[ $name == session ]]; then
      if command -v hyprctl > /dev/null 2>&1; then
        record PASS session "dry-run: planned: $planned"
      else
        record PASS session "dry-run: planned: $planned (hyprctl not found here)"
      fi
    elif [[ $name == scripts ]]; then
      check_scripts
    elif [[ -r $hypr/$script ]]; then
      record PASS "$name" "dry-run: planned: $planned"
    else
      record FAIL "$name" "dry-run: $script missing in $hypr"
    fi
  else
    "check_${name//-/_}"
  fi
done

passed=0 failed=0 skipped=0
for r in "${results[@]}"; do
  IFS=$'\t' read -r st _ _ <<< "$r"
  case $st in
    PASS) passed=$(( passed + 1 )) ;;
    FAIL) failed=$(( failed + 1 )) ;;
    *) skipped=$(( skipped + 1 )) ;;
  esac
done
total=$(( passed + failed + skipped ))

if (( json )); then
  {
    for r in "${results[@]}"; do printf '%s\n' "$r"; done
  } | jq -R -s --argjson dry "$( (( dry_run )) && echo true || echo false )" \
      --argjson p "$passed" --argjson f "$failed" --argjson k "$skipped" --argjson t "$total" '
    {dry_run: $dry,
     results: [split("\n")[] | select(length > 0) | split("\t")
               | {status: .[0], name: .[1], detail: (.[2] // "")}],
     passed: $p, failed: $f, skipped: $k, total: $t}'
else
  (( dry_run )) && echo "dry-run: planned checks (scripts in $hypr)"
  for r in "${results[@]}"; do
    IFS=$'\t' read -r st name detail <<< "$r"
    if [[ -n $detail ]]; then printf '%s %s: %s\n' "$st" "$name" "$detail"
    else printf '%s %s\n' "$st" "$name"; fi
  done
  echo "Passed: $passed, Failed: $failed, Skipped: $skipped, Total: $total"
fi

(( failed == 0 ))
