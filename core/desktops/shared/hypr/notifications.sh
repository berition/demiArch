#!/usr/bin/env bash
# Notifications settings (#287): where swaync shows notification popups, opened from the dA
# Settings Hub (settings.sh) and the main launcher. A native GTK3 + gtk-layer-shell menu
# (demiarch_menu.py), like the Windows page.
#
#   notifications.sh [--anchor CORNER]    the position choices, centred, or in CORNER with
#                                         --anchor (#167)
#   notifications.sh start                render the swaync config for the saved position and
#                                         start swaync with it (autostart.lua at login)
#   notifications.sh status               the saved position, the popup corner it gives, and
#                                         the control center corner
#   notifications.sh get                  the saved position
#   notifications.sh set POSITION [--dry-run]
#                                         save POSITION, render the config and reload swaync;
#                                         --dry-run only prints what would change
#   notifications.sh render               render the config for the saved position and print
#                                         its path
#
# POSITION is bottom-right (default), top-right, bottom-left, top-left, top-center, or
# bottom-center.
#
# The saved choice lives in ~/.config/demiarch/notification-position. ~/.config/swaync/config.json
# is a link into the toolbox that converge keeps in place, so it is never edited: it is the
# template. The config swaync runs with is rendered from it into
# ~/.config/demiarch/swaync-config.json with positionX and positionY set for the saved position.
# The control center keeps its own control-center-positionX/Y (bottom right). swaync finds its
# stylesheet next to the config, so the rendered config is always started with
# -s ~/.config/swaync/style.css, which keeps the wallpaper colors (@import "colors.css").
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
config_home=${XDG_CONFIG_HOME:-$HOME/.config}
config_dir=$config_home/demiarch
setting_file=$config_dir/notification-position
rendered=$config_dir/swaync-config.json
template=$config_home/swaync/config.json
style=$config_home/swaync/style.css
default_position=bottom-right
positions=(bottom-right top-right bottom-left top-left top-center bottom-center)

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "$1" "$2" 2>/dev/null; return 0; }

die() { echo "notifications.sh: $*" >&2; exit 1; }

is_valid() {
  local p
  for p in "${positions[@]}"; do [[ $1 == "$p" ]] && return 0; done
  return 1
}

# current: the saved position, or the default when none is saved or it is not valid.
current() {
  local saved=''
  [[ -r $setting_file ]] && saved=$(head -n 1 "$setting_file" | tr -d '[:space:]' || true)
  if is_valid "$saved"; then printf '%s' "$saved"; else printf '%s' "$default_position"; fi
}

position_x() { case $1 in *-left) printf 'left' ;; *-center) printf 'center' ;; *) printf 'right' ;; esac; }
position_y() { case $1 in top-*) printf 'top' ;; *) printf 'bottom' ;; esac; }

describe() {
  case $1 in
    bottom-right)  printf 'Bottom right corner (default)' ;;
    top-right)     printf 'Top right corner' ;;
    bottom-left)   printf 'Bottom left corner' ;;
    top-left)      printf 'Top left corner' ;;
    top-center)    printf 'Centred at the top' ;;
    bottom-center) printf 'Centred at the bottom' ;;
  esac
}

# template_path: the shipped swaync config (followed through its link), or nothing.
template_path() {
  if [[ -f $template ]]; then printf '%s' "$template"
  elif [[ -f $here/../swaync/config.json ]]; then printf '%s' "$here/../swaync/config.json"
  fi
}

# render_to FILE POSITION: write the template with POSITION applied to FILE.
render_to() {
  local out=$1 position=$2 src
  src=$(template_path)
  [[ -n $src ]] || { echo "notifications.sh: swaync config not found ($template)" >&2; return 1; }
  python3 - "$src" "$out" "$(position_x "$position")" "$(position_y "$position")" <<'PY'
import json, sys
src, out, x, y = sys.argv[1:5]
with open(src, encoding="utf-8") as fh:
    config = json.load(fh)
config["positionX"] = x
config["positionY"] = y
with open(out, "w", encoding="utf-8") as fh:
    json.dump(config, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
PY
}

# render: render the config for the saved position into $rendered, atomically.
render() {
  local tmp
  mkdir -p "$config_dir" || return 1
  tmp=$(mktemp "$rendered.XXXXXX") || return 1
  if render_to "$tmp" "$(current)"; then
    mv -f "$tmp" "$rendered" || { rm -f "$tmp"; return 1; }
  else
    rm -f "$tmp"
    return 1
  fi
}

# swaync_pids: the running swaync processes of this account.
swaync_pids() { pgrep -u "$(id -u)" -x swaync 2>/dev/null || true; }

# runs_rendered PID: whether that swaync was started with the rendered config (-c PATH).
runs_rendered() {
  local prev='' arg
  [[ -r /proc/$1/cmdline ]] || return 1
  while IFS= read -r -d '' arg; do
    if [[ $prev == -c || $prev == --config ]]; then
      [[ $arg == "$rendered" ]] && return 0
    fi
    [[ $arg == --config=* && ${arg#--config=} == "$rendered" ]] && return 0
    prev=$arg
  done < "/proc/$1/cmdline"
  return 1
}

bounded() { if command -v timeout >/dev/null; then timeout 5 "$@"; else "$@"; fi; }

# Panel clearance (#384): notification-clearance.py keeps notifications clear of a panel open
# in their corner by writing ~/.config/swaync/demiarch-panel-offset.css, which style.css
# imports. The offset file must exist before swaync loads the stylesheet, and a new position
# can change which panels the notifications need to clear.
offset_css=$config_home/swaync/demiarch-panel-offset.css
clearance=$here/notification-clearance.py

ensure_offset_css() {
  [[ -e $offset_css ]] && return 0
  mkdir -p "$(dirname "$offset_css")" 2>/dev/null || return 0
  printf '%s\n' '/* demiArch #384: written by notification-clearance.py while a panel is open. */' \
    > "$offset_css" 2>/dev/null || true
}

recompute_clearance() {
  [[ -f $clearance ]] && command -v python3 >/dev/null || return 0
  bounded python3 "$clearance" apply >/dev/null 2>&1 || true
}

start_swaync() {
  if [[ -f $style ]]; then
    setsid swaync -c "$rendered" -s "$style" >/dev/null 2>&1 9>&- &
  else
    setsid swaync -c "$rendered" >/dev/null 2>&1 9>&- &
  fi
}

# systemd (autostart and D-Bus activation) is the only starter when the user manager runs.
user_systemd_running() {
  command -v systemctl >/dev/null 2>&1 &&
    bounded systemctl --user show-environment >/dev/null 2>&1
}

start_systemd_swaync() {
  # autostart.lua imports the session environment in parallel; swaync.service needs it.
  if [[ -n ${WAYLAND_DISPLAY:-} ]]; then
    bounded systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE >/dev/null 2>&1 || true
  fi
  systemctl --user start swaync.service
}

# apply: make a running swaync use the rendered config. A swaync started with it only reloads
# the config (swaync-client -R). One started without it (a session from before this setting,
# until the next login) is replaced by one started with it.
apply() {
  local pid uses_rendered=1 any=0
  for pid in $(swaync_pids); do
    any=1
    runs_rendered "$pid" || uses_rendered=0
  done
  (( any )) || return 0
  if (( uses_rendered )); then
    command -v swaync-client >/dev/null || return 0
    bounded swaync-client -R >/dev/null 2>&1 || true
    return 0
  fi
  if user_systemd_running; then
    if bounded systemctl --user is-active --quiet swaync.service; then
      systemctl --user restart swaync.service
      return
    fi
    # A swaync left over from before systemd became the starter.
    for pid in $(swaync_pids); do
      kill "$pid" 2>/dev/null || true
    done
    local _attempt
    for _attempt in 1 2 3 4 5 6 7 8 9 10; do
      [[ -n $(swaync_pids) ]] || break
      sleep 0.1
    done
    [[ -z $(swaync_pids) ]] || return 1
    start_systemd_swaync
    return
  fi
  # swaync --replace stays running as the new daemon, so it is detached like start_swaync and
  # never put under bounded (timeout 5 would stop it after 5 seconds).
  command -v swaync >/dev/null || return 0
  if [[ -f $style ]]; then
    setsid swaync --replace -c "$rendered" -s "$style" >/dev/null 2>&1 9>&- &
  else
    setsid swaync --replace -c "$rendered" >/dev/null 2>&1 9>&- &
  fi
}

status() {
  local position cc_x=right cc_y=bottom src
  position=$(current)
  src=$(template_path)
  if [[ -n $src ]]; then
    read -r cc_x cc_y < <(python3 - "$src" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
x = c.get("control-center-positionX", "none")
y = c.get("control-center-positionY", "none")
print(c.get("positionX", "right") if x in (None, "none") else x,
      c.get("positionY", "top") if y in (None, "none") else y)
PY
    ) || { cc_x=right; cc_y=bottom; }
  fi
  printf 'Notification position: %s\n' "$position"
  printf 'positionX: %s\n' "$(position_x "$position")"
  printf 'positionY: %s\n' "$(position_y "$position")"
  printf 'Control center: %s %s\n' "$cc_x" "$cc_y"
}

# save POSITION DRY: validate, then save, render and apply unless DRY is 1.
save() {
  local position=${1:-} dry=${2:-0} before tmp
  if ! is_valid "$position"; then
    echo "notifications.sh: invalid notification position '$position' (expected: ${positions[*]})" >&2
    return 1
  fi
  before=$(current)
  if (( dry )); then
    if [[ $before == "$position" ]]; then
      printf 'dry-run: notification position is already %s; nothing would change\n' "$position"
    else
      printf 'dry-run: would set notification position from %s to %s and reload swaync\n' "$before" "$position"
    fi
    return 0
  fi
  mkdir -p "$config_dir" || return 1
  tmp=$(mktemp "$setting_file.XXXXXX") || return 1
  printf '%s\n' "$position" > "$tmp"
  mv -f "$tmp" "$setting_file" || return 1
  render || return 1
  apply
  recompute_clearance
  notify "Notifications" "Notification position: $position ($(describe "$position"))"
}

# --anchor CORNER / --corner CORNER (#167): open in the corner of the menu that launched us.
menu_py=$here/demiarch_menu.py
# shellcheck source-path=SCRIPTDIR
# shellcheck source=menu-helper.sh
. "$here/menu-helper.sh"

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/notifications-settings.py ]]; then
    if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
      # Open this panel as a page of the combined Settings window (#661).
      unset DEMIARCH_ROFI_ANCHOR
      exec python3 "$here/settings-window.py" notifications
    fi
    exec python3 "$here/notifications-settings.py" "$@"
  fi
  die "python3 or notifications-settings.py is missing, so the Notifications settings window cannot open"
}

menu_anchor=center
anchor_given=0
dry=0
as_json=0
dump_json=0
declare -a args=()
while (( $# )); do
  case $1 in
    --anchor|--corner)
      menu_anchor=${2:-center}; anchor_given=1; shift 2 2>/dev/null || shift $# ;;
    --anchor=*|--corner=*)
      menu_anchor=${1#*=}; anchor_given=1; shift ;;
    --dry-run|dry-run)
      dry=1; shift ;;
    --json)
      as_json=1; shift ;;
    --dump)
      dump_json=1; shift ;;
    *)
      args+=("$1"); shift ;;
  esac
done
set -- "${args[@]}"

usage() {
  echo "usage: notifications.sh [settings [--dump] | menu | --anchor CORNER | start | render | status | last | get | set POSITION [--dry-run]]" >&2
}

# Default invocation opens the full centered GTK3 settings window (#326).
# Explicit non-center --anchor, "menu", or --dry-run keeps the corner popup menu.
cmd=${1:-}
if [[ -z $cmd ]]; then
  if (( dry )) || { (( anchor_given )) && [[ $menu_anchor != center ]]; }; then
    cmd=menu
  else
    cmd=settings
  fi
fi

if (( dry )) && [[ $cmd != set && $cmd != menu ]]; then
  die "--dry-run goes with set POSITION or menu"
fi

case $cmd in
  settings)
    if (( dump_json )); then
      settings_window --dump
    else
      settings_window
    fi
    exit ;;
  start)
    (( $# == 1 )) || die "start takes no arguments"
    command -v swaync >/dev/null || die "swaync is not installed"
    ensure_offset_css
    [[ -z $(swaync_pids) ]] || exit 0
    if user_systemd_running; then
      render || true
      start_systemd_swaync
      exit $?
    fi
    if render; then
      start_swaync
    else
      exec swaync
    fi
    exit ;;
  service)
    # Foreground entry point for swaync.service, including D-Bus activation.
    (( $# == 1 )) || die "service takes no arguments"
    ensure_offset_css
    if render; then
      if [[ -f $style ]]; then
        exec swaync -c "$rendered" -s "$style"
      else
        exec swaync -c "$rendered"
      fi
    fi
    exec swaync
    ;;
  render)
    (( $# == 1 )) || die "render takes no arguments"
    render || exit 1
    recompute_clearance
    printf '%s\n' "$rendered"
    exit ;;
  status)
    (( $# == 1 )) || die "status takes no arguments"
    status; exit ;;
  last)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu last "${extra[@]}"; exit $? ;;
  get)
    (( $# == 1 )) || die "get takes no arguments"
    current; echo
    exit ;;
  set)
    (( $# == 2 )) || die "set needs a position (${positions[*]})"
    save "$2" "$dry"; exit ;;
  menu) ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) usage; exit 1 ;;
esac

now=$(current)
rows=()
for p in "${positions[@]}"; do
  badge=""
  [[ $p == "$now" ]] && badge="current"
  rows+=("$p"$'\t'"$p"$'\t'"$(describe "$p")"$'\t'"preferences-system-notifications"$'\t'""$'\t'"$badge")
done

margs=(run --menu-id notifications --title "Notifications" --subtitle "$now" --anchor "$menu_anchor" --width 460 --no-search --output id --stdin-format tsv)
(( dry )) && margs+=(--dry-run)
(( as_json )) && margs+=(--json)

if (( dry )); then
  printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}"
  exit $?
fi

pick=$(printf '%s\n' "${rows[@]}" | run_menu "${margs[@]}") || exit 0
[[ -n $pick ]] || exit 0
if [[ $pick == "$now" ]]; then
  notify "Notifications" "Notification position is already set to $now"
else
  save "$pick" 0
fi
