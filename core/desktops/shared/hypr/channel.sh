#!/usr/bin/env bash
# Update channel: which demiArch the machine follows when it updates (demiArch #42).
# Opened from the dA Settings Hub (settings.sh) and the main launcher. A rofi dmenu in the
# launcher's theme, like Display settings, listing the known channels with the current one
# marked.
#
#   channel.sh [--anchor CORNER]
#                         the menu, centred, or in CORNER with --anchor (#167)
#   channel.sh current    print the saved update channel (main when none is saved)
#   channel.sh set NAME   save the update channel NAME (main or staging)
#
# The channel is saved as DEMIARCH_CHANNEL in /etc/demiarch/state.conf, which only root
# writes, so saving runs "demiarch channel set NAME". When that needs the sudo password and
# there is no terminal (the Settings Hub), it opens a small terminal that asks for it.
set -uo pipefail

# Resolve $0 first, in case the script is reached through a symlink.
here=$(dirname "$(readlink -f "$0")")
# The toolbox is core/ in a checkout and /usr/local/lib/demiarch when installed; both hold
# this folder three levels down (desktops/shared/hypr) and bin/demiarch.
toolbox=$(cd "$here/../../.." && pwd)

# find_demiarch: the demiarch command, in this order: $DEMIARCH_COMMAND, the toolbox's own
# bin/demiarch, demiarch on PATH, /usr/local/bin/demiarch (demiArch #57).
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

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Update channel" "$1" 2>/dev/null; return 0; }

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

# known_channels NOW: the channels the menu offers, plus the current one if it is another name.
known_channels() {
  printf 'main\nstaging\n'
  [[ $1 == main || $1 == staging ]] || printf '%s\n' "$1"
}

state_path=${DEMIARCH_STATE_FILE:-${DEMIARCH_DESTDIR:-}/etc/demiarch/state.conf}

# can_write_state: saving needs no password (root, or a writable state file or folder).
can_write_state() {
  local dir
  [[ $EUID -eq 0 ]] && return 0
  if [[ -e $state_path ]]; then [[ -w $state_path ]]; return; fi
  dir=$(dirname "$state_path")
  while [[ ! -d $dir ]]; do dir=$(dirname "$dir"); done
  [[ -w $dir ]]
}

# save NAME: save the channel, asking for the sudo password in a terminal when needed.
save() {
  local name=$1 out rc=0
  if can_write_state; then
    out=$("$demiarch" channel set "$name" 2>&1) || rc=$?
  elif [[ -t 0 ]]; then
    "$demiarch" channel set "$name" || rc=$?
    return "$rc"
  elif command -v ghostty >/dev/null; then
    ghostty --class=org.demiarch.float --title="demiArch update channel" -e bash -c \
      '"$1" channel set "$2"; rc=$?; echo; read -rp "Press Enter to close. " _; exit $rc' \
      _ "$demiarch" "$name" || rc=$?
    if (( rc == 0 )) && [[ $(current) == "$name" ]]; then
      notify "Update channel: $name ($(follows "$name"))"
    else
      notify "The update channel was not changed"
    fi
    return "$rc"
  else
    notify "Changing the update channel needs the sudo password. Run in a terminal: sudo demiarch channel set $name"
    return 1
  fi
  if (( rc == 0 )); then notify "Update channel: $name ($(follows "$name"))"
  else notify "Could not change the update channel${out:+: $out}"
  fi
  return "$rc"
}

# --anchor CORNER (#167): the menu opens in the corner of the rofi menu it was opened from,
# such as the Settings Hub in the top-left corner or the app drawer in the bottom-left
# corner. settings.sh passes that corner as --anchor; the app drawer leaves it in
# DEMIARCH_ROFI_ANCHOR, which is used when no --anchor is given. Without either the menu stays centred.
anchor_given=0
for arg in "$@"; do
  [[ $arg == --anchor || $arg == --anchor=* ]] && anchor_given=1
done
# shellcheck source=core/desktops/shared/hypr/rofi-anchor.sh
source "$here/rofi-anchor.sh"
rofi_anchor_take "$@"
set -- "${rofi_anchor_rest[@]}"
if (( ! anchor_given )) && [[ -n ${DEMIARCH_ROFI_ANCHOR:-} ]]; then
  rofi_anchor_take --anchor "$DEMIARCH_ROFI_ANCHOR"
fi

case ${1:-menu} in
  current) current; echo; exit ;;
  set)     save "${2:-}"; exit ;;
  menu)    ;;
  *) echo "channel.sh: unknown option $1 (menu, current, set NAME)" >&2; exit 1 ;;
esac

# The menu this one replaces (the Settings Hub, the app drawer or the updates menu) leaves
# a handoff marker so the backdrop stays up in the gap between the two (#196). Once this
# menu has closed, the marker is no longer needed.
handoff=${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$(id -u)
trap 'rm -f "$handoff"' EXIT

command -v rofi >/dev/null || { echo "channel.sh: rofi is not installed" >&2; exit 1; }

now=$(current)
declare -a names=() rows=()
while read -r name; do
  [[ -n $name ]] || continue
  names+=("$name")
  if [[ $name == "$now" ]]; then rows+=("$name   $(follows "$name")   (current)")
  else rows+=("$name   $(follows "$name")")
  fi
done < <(known_channels "$now")

"$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)
rofi_anchor_theme

lines=${#names[@]}
index=$(printf '%s\n' "${rows[@]}" \
  | rofi -dmenu -i -no-custom -format i -p "Update channel: $now" \
      "${rofi_anchor_args[@]}" \
      -theme-str "window { width: 420px; height: 0px; } listview { lines: $lines; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; }" "${rofi_anchor_late_args[@]}") || exit 0

[[ $index =~ ^[0-9]+$ && $index -lt ${#names[@]} ]] || exit 0
pick=${names[$index]}
[[ $pick != "$now" ]] || { notify "Update channel is already $now"; exit 0; }
save "$pick"
