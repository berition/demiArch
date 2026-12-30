#!/usr/bin/env bash
# Update channel: which demiArch the machine follows when it updates (demiArch #42).
# Opened from the updates right-click menu on the bar (the Settings Hub no longer lists an
# Update channel entry; the demiArch Updater has the channel dropdown, #401). A native GTK3 +
# gtk-layer-shell menu (demiarch_menu.py) listing the known channels with the current one
# marked.
#
#   channel.sh [--anchor CORNER]
#                         the menu, centred, or in CORNER with --anchor / --corner (#167)
#   channel.sh current    print the saved update channel (main when none is saved)
#   channel.sh set NAME   save the update channel NAME (main or staging)
#   channel.sh --dry-run [--json]
#                         validate menu spec and placement without opening a window
#
# The channel is saved as DEMIARCH_CHANNEL in /etc/demiarch/state.conf, which only root
# writes, so saving runs "demiarch channel set NAME". When that needs the sudo password and
# there is no terminal (the Settings Hub), it opens a small terminal that asks for it.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
toolbox=$(cd "$here/../../.." && pwd)
menu_py=$here/demiarch_menu.py

# shellcheck source-path=SCRIPTDIR
# shellcheck source=menu-helper.sh
. "$here/menu-helper.sh"

find_demiarch() {
  local found
  if [[ -n ${DEMIARCH_COMMAND:-} ]]; then
    printf '%s' "$DEMIARCH_COMMAND"
  elif [[ -x $toolbox/bin/demiarch ]]; then
    printf '%s' "$toolbox/bin/demiarch"
  elif found=$(command -v demiarch 2>/dev/null) && [[ -n $found ]]; then
    printf '%s' "$found"
  else
    printf '%s' /usr/local/bin/demiarch
  fi
}
demiarch=$(find_demiarch)

# notify MESSAGE [URGENCY]: normal urgency unless the caller passes critical (warnings, #417).
notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u "${2:-normal}" "Update channel" "$1" 2>/dev/null; return 0; }

current() {
  local now
  now=$("$demiarch" channel status 2>/dev/null | sed -n 's/^Update channel: \([^ ]*\).*/\1/p')
  printf '%s' "${now:-main}"
}

follows() {
  case $1 in
    main) printf 'latest stable release' ;;
    *)    printf '%s branch' "$1" ;;
  esac
}

known_channels() {
  printf 'main\nstaging\n'
  [[ $1 == main || $1 == staging ]] || printf '%s\n' "$1"
}

state_path=${DEMIARCH_STATE_FILE:-${DEMIARCH_DESTDIR:-}/etc/demiarch/state.conf}

can_write_state() {
  local dir
  [[ $EUID -eq 0 ]] && return 0
  if [[ -e $state_path ]]; then [[ -w $state_path ]]; return; fi
  dir=$(dirname "$state_path")
  while [[ ! -d $dir ]]; do dir=$(dirname "$dir"); done
  [[ -w $dir ]]
}

save() {
  local name=$1 out rc=0
  if can_write_state; then
    out=$("$demiarch" channel set "$name" 2>&1) || rc=$?
  elif [[ -t 0 ]]; then
    "$demiarch" channel set "$name" || rc=$?
    return "$rc"
  elif { [[ -f $here/app-open.sh ]] && "$here/app-open.sh" resolve terminal >/dev/null; } || { [[ ! -f $here/app-open.sh ]] && command -v ghostty >/dev/null; }; then
    local -a terminal_launch=(ghostty)
    [[ ! -f $here/app-open.sh ]] || terminal_launch=("$here/app-open.sh" terminal)
    "${terminal_launch[@]}" --class=org.demiarch.float --title="demiArch update channel" -e bash -c \
      '"$1" channel set "$2"; rc=$?; echo; read -rp "Press Enter to close. " _; exit $rc' \
      _ "$demiarch" "$name" || rc=$?
    if (( rc == 0 )) && [[ $(current) == "$name" ]]; then
      notify "Update channel: $name ($(follows "$name"))"
    else
      notify "The update channel was not changed" critical
    fi
    return "$rc"
  else
    notify "Changing the update channel needs the sudo password. Run in a terminal: sudo demiarch channel set $name" critical
    return 1
  fi
  if (( rc == 0 )); then notify "Update channel: $name ($(follows "$name"))"
  else notify "Could not change the update channel${out:+: $out}" critical
  fi
  return "$rc"
}

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/channel-settings.py ]]; then
    exec python3 "$here/channel-settings.py" "$@"
  fi
  echo "channel.sh: python3 or channel-settings.py is missing, so the Update channel window cannot open" >&2
  exit 1
}

menu_anchor=center
anchor_given=0
dry_run=0
as_json=0
dump_json=0
declare -a rest=()
while (( $# )); do
  case $1 in
    --anchor|--corner)
      menu_anchor=${2:-center}; anchor_given=1; shift 2 2>/dev/null || shift $# ;;
    --anchor=*|--corner=*)
      menu_anchor=${1#*=}; anchor_given=1; shift ;;
    --dry-run)
      dry_run=1; shift ;;
    --json)
      as_json=1; shift ;;
    --dump)
      dump_json=1; shift ;;
    *)
      rest+=("$1"); shift ;;
  esac
done
set -- "${rest[@]}"

# Default invocation opens the full centered GTK3 settings window (#326).
# Explicit non-center --anchor (e.g. bar update badge right-click menu), "menu", or --dry-run
# keeps the corner popup menu.
cmd=${1:-}
if [[ -z $cmd ]]; then
  if (( dry_run )) || { (( anchor_given )) && [[ $menu_anchor != center ]]; }; then
    cmd=menu
  else
    cmd=settings
  fi
fi

case $cmd in
  settings)
    if (( dump_json )); then
      settings_window --dump
    else
      settings_window
    fi
    exit ;;
  current) current; echo; exit ;;
  set)     save "${2:-}"; exit ;;
  status)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu status "${extra[@]}"; exit $? ;;
  last)
    extra=()
    (( as_json )) && extra+=(--json)
    run_menu last "${extra[@]}"; exit $? ;;
  menu)    ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) echo "channel.sh: unknown option $1 (settings, menu, current, set NAME, status, last)" >&2; exit 1 ;;
esac

now=$(current)
declare -a rows=()
while read -r name; do
  [[ -n $name ]] || continue
  badge=""
  [[ $name == "$now" ]] && badge="current"
  rows+=("$name"$'\t'"$name"$'\t'"$(follows "$name")"$'\t'"system-software-update"$'\t'""$'\t'"$badge")
done < <(known_channels "$now")

args=(run --menu-id channel --title "Update channel" --subtitle "$now" --anchor "$menu_anchor" --width 380 --no-search --output id --stdin-format tsv)
(( dry_run )) && args+=(--dry-run)
(( as_json )) && args+=(--json)

if (( dry_run )); then
  printf '%s\n' "${rows[@]}" | run_menu "${args[@]}"
  exit $?
fi

pick=$(printf '%s\n' "${rows[@]}" | run_menu "${args[@]}") || exit 0
[[ -n $pick ]] || exit 0
[[ $pick != "$now" ]] || { notify "Update channel is already $now"; exit 0; }
save "$pick"
