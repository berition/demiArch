#!/usr/bin/env bash
# Hyprland settings (#420): expose all Hyprland 0.57.2 compositor settings as GUI
# elements, opened from the dA Settings Hub (settings.sh) and the main launcher.
#
#   hyprland-settings.sh                     open the GTK3 Hyprland settings window
#   hyprland-settings.sh list [--category C] list options
#   hyprland-settings.sh get [KEY]           show current value or saved overrides
#   hyprland-settings.sh set KEY VALUE [--dry-run]
#   hyprland-settings.sh reset [KEY | --category C] [--dry-run]
#   hyprland-settings.sh status [--json]     show override count and paths
#   hyprland-settings.sh dump                dump full schema + current values as JSON
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
if command -v python3 >/dev/null && [[ -f $here/hyprland-settings.py ]]; then
  if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
    # Open this panel as a page of the combined Settings window (#661).
    unset DEMIARCH_ROFI_ANCHOR
    exec python3 "$here/settings-window.py" windows
  fi
  exec python3 "$here/hyprland-settings.py" "$@"
fi
echo "hyprland-settings.sh: python3 or hyprland-settings.py is missing, so the Hyprland settings window cannot open" >&2
exit 1
