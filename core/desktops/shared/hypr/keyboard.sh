#!/usr/bin/env bash
# Keyboard settings (#388): swap Caps Lock and Super (Windows) keys, opened from the dA
# Settings Hub (settings.sh) and the main launcher. The window is the native GTK3 app
# keyboard-settings.py; this script keeps the saved choice and the command line.
#
#   keyboard.sh                     the Keyboard settings window
#   keyboard.sh settings            the Keyboard settings window
#   keyboard.sh status              the saved choice and the last action
#   keyboard.sh get                 on or off
#   keyboard.sh set on|off [--dry-run]
#                                   save the choice and reload Hyprland; --dry-run only
#                                   prints what would change
#   keyboard.sh toggle [--dry-run]  switch the choice
#   keyboard.sh last                the last recorded action
#
# Off by default. The choice is saved in ~/.config/demiarch/caps-super-swap, which updates
# never replace. mode-common.lua reads it on every start and reload: when it is on, Hyprland
# loads a keymap with the Caps Lock key and the Super keys exchanged (input:kb_file), built
# from the keyboard layout and kb_options in effect so other options stay as they are.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
swap_py=$here/caps-super-swap.py

die() { echo "keyboard.sh: $*" >&2; exit 1; }

need_py() {
  [[ -r $swap_py ]] || die "caps-super-swap.py is missing"
  command -v python3 >/dev/null || die "python3 is missing"
}

in_hyprland() { [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null; }

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/keyboard-settings.py ]]; then
    exec python3 "$here/keyboard-settings.py" "$@"
  fi
  die "python3 or keyboard-settings.py is missing, so the Keyboard settings window cannot open"
}

dry=0
as_json=0
declare -a args=()
while (( $# )); do
  case $1 in
    --dry-run|dry-run) dry=1; shift ;;
    --json) as_json=1; shift ;;
    *) args+=("$1"); shift ;;
  esac
done
set -- "${args[@]}"

cmd=${1:-settings}
if (( dry )) && [[ $cmd != set && $cmd != toggle ]]; then
  die "--dry-run goes with set on|off or toggle"
fi

case $cmd in
  settings)
    if (( as_json )); then settings_window --dump; fi
    settings_window ;;
  status|get|last)
    (( $# == 1 )) || die "$cmd takes no arguments"
    need_py
    python3 "$swap_py" "$cmd"; exit $? ;;
  set)
    (( $# == 2 )) || die "set needs a value (on or off)"
    need_py
    extra=()
    (( dry )) && extra+=(--dry-run)
    python3 "$swap_py" set "$2" "${extra[@]}" || exit $?
    if (( ! dry )) && in_hyprland; then hyprctl reload >/dev/null 2>&1 || true; fi
    exit 0 ;;
  toggle)
    (( $# == 1 )) || die "toggle takes no arguments"
    need_py
    extra=()
    (( dry )) && extra+=(--dry-run)
    python3 "$swap_py" toggle "${extra[@]}" || exit $?
    if (( ! dry )) && in_hyprland; then hyprctl reload >/dev/null 2>&1 || true; fi
    exit 0 ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) die "unknown command $cmd (settings, status, get, set on|off, toggle, last)" ;;
esac
