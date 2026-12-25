#!/usr/bin/env bash
# Title bars (hyprbars): choose which desktop modes show window title bars (#172).
# Opened from the dA Settings Hub (settings.sh) and the main launcher. A rofi dmenu in the
# launcher's theme, like Update channel, listing the four choices with the current one marked.
#
#   titlebars.sh [--anchor CORNER]
#                         the menu, centred, or in CORNER with --anchor (#167)
#   titlebars.sh current  print the saved choice (floating when none is saved)
#   titlebars.sh set MODE save MODE (both, tiling, floating, or never) and reload Hyprland
#
# Saved as one word in ~/.config/demiarch/hyprbars (read by mode-common.lua on reload).
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
config_dir=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch
config_file=$config_dir/hyprbars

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

# --anchor CORNER (#167): open in the corner of the rofi menu that launched us.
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
  *) echo "titlebars.sh: unknown option $1 (menu, current, set MODE)" >&2; exit 1 ;;
esac

# Clean up the backdrop handoff marker left by the Settings Hub or app drawer (#196).
handoff=${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$(id -u)
trap 'rm -f "$handoff"' EXIT

command -v rofi >/dev/null || { echo "titlebars.sh: rofi is not installed" >&2; exit 1; }

now=$(current)
declare -a names=(floating tiling both never) rows=()
for name in "${names[@]}"; do
  if [[ $name == "$now" ]]; then rows+=("$name   $(describe "$name")   (current)")
  else rows+=("$name   $(describe "$name")")
  fi
done

"$here/rofi-backdrop.sh"
rofi_anchor_theme

lines=${#names[@]}
index=$(printf '%s\n' "${rows[@]}" \
  | rofi -dmenu -i -no-custom -format i -p "Title bars: $now" \
      "${rofi_anchor_args[@]}" \
      -theme-str "window { width: 420px; height: 0px; } listview { lines: $lines; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; }" "${rofi_anchor_late_args[@]}") || exit 0

[[ $index =~ ^[0-9]+$ && $index -lt ${#names[@]} ]] || exit 0
pick=${names[$index]}
[[ $pick != "$now" ]] || { notify "Title bars are already set to $now"; exit 0; }
save "$pick"
