#!/usr/bin/env bash
# Title bars (hyprbars): choose which desktop modes show window title bars (#172).
# Opened from the dA Settings Hub (settings.sh) and the main launcher. A native GTK3 +
# gtk-layer-shell menu (demiarch_menu.py) listing the four choices with the current one marked.
#
#   titlebars.sh [--anchor CORNER]
#                         the Title bars setting on the Windows page of Settings
#                         (--anchor / --corner are accepted and ignored)
#   titlebars.sh current  print the saved choice (floating when none is saved)
#   titlebars.sh set MODE save MODE (both, tiling, floating, or never) and reload Hyprland
#   titlebars.sh --dry-run [--json]
#                         validate menu spec and placement without opening a window
#
# Saved as one word in ~/.config/demiarch/hyprbars (read by mode-common.lua on reload).
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
menu_py=$here/demiarch_menu.py
config_dir=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch
config_file=$config_dir/hyprbars

# shellcheck source-path=SCRIPTDIR
# shellcheck source=menu-helper.sh
. "$here/menu-helper.sh"

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Title bars" "$1" 2>/dev/null; return 0; }

is_valid() {
  case $1 in
    both|tiling|floating|never) return 0 ;;
    *) return 1 ;;
  esac
}

current() {
  local saved=''
  [[ -r $config_file ]] && saved=$(head -n 1 "$config_file" | tr -d '[:space:]' || true)
  if is_valid "$saved"; then
    printf '%s' "$saved"
  else
    printf 'floating'
  fi
}

describe() {
  case $1 in
    floating) printf 'Floating mode only (default)' ;;
    tiling)   printf 'Tiling mode only' ;;
    both)     printf 'Both Floating and Tiling modes' ;;
    never)    printf 'Never show title bars' ;;
  esac
}

in_hyprland() { [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null; }

save() {
  local value=${1:-} tmp
  if ! is_valid "$value"; then
    echo "titlebars.sh: invalid choice '$value' (expected: both, tiling, floating, never)" >&2
    return 1
  fi
  mkdir -p "$config_dir"
  tmp=$(mktemp "$config_file.XXXXXX") || return 1
  printf '%s\n' "$value" > "$tmp"
  mv -f "$tmp" "$config_file"
  if in_hyprland; then
    hyprctl reload >/dev/null 2>&1 || true
  fi
  notify "Title bars: $value ($(describe "$value"))"
}

menu_anchor=center
anchor_given=0
dry_run=0
as_json=0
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
    *)
      rest+=("$1"); shift ;;
  esac
done
set -- "${rest[@]}"
if (( ! anchor_given )) && [[ -n ${DEMIARCH_ROFI_ANCHOR:-} ]]; then
  menu_anchor=$DEMIARCH_ROFI_ANCHOR
fi

case ${1:-menu} in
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
  *) echo "titlebars.sh: unknown option $1 (menu, current, set MODE, status, last)" >&2; exit 1 ;;
esac

if (( ! dry_run )) && command -v python3 >/dev/null && [[ -f $here/settings-window.py ]]; then
  unset DEMIARCH_ROFI_ANCHOR
  exec python3 "$here/settings-window.py" windows --setting windows/title-bars
fi

now=$(current)
declare -a names=(floating tiling both never) rows=()
for name in "${names[@]}"; do
  badge=""
  [[ $name == "$now" ]] && badge="current"
  rows+=("$name"$'\t'"$name"$'\t'"$(describe "$name")"$'\t'"preferences-system-windows"$'\t'""$'\t'"$badge")
done

args=(run --menu-id titlebars --title "Title bars" --subtitle "$now" --anchor "$menu_anchor" --width 400 --no-search --output id --stdin-format tsv)
(( dry_run )) && args+=(--dry-run)
(( as_json )) && args+=(--json)

if (( dry_run )); then
  printf '%s\n' "${rows[@]}" | run_menu "${args[@]}"
  exit $?
fi

pick=$(printf '%s\n' "${rows[@]}" | run_menu "${args[@]}") || exit 0
[[ -n $pick ]] || exit 0
[[ $pick != "$now" ]] || { notify "Title bars are already set to $now"; exit 0; }
save "$pick"
