#!/usr/bin/env bash
# Cursor settings (#516): configure demiarch-cursor, switch cursor themes, and import themes.
# Opened from the dA Settings Hub (settings.sh) and the main launcher.
#
#   cursor.sh                       open the GTK3 Cursor settings window
#   cursor.sh status [--json]       demiarch-cursor settings and the chosen theme
#   cursor.sh list [--json]         installed Xcursor and Hyprcursor themes
#   cursor.sh set SETTING VALUE     theme NAME, theme-size N, enabled on|off, size N, morph MS, morph-style parametric|blend
#   cursor.sh reset SETTING         enabled, size, morph, morph-style, theme, theme-size, or all
#   cursor.sh install PATH [--json] install cursor themes from an archive or folder
#   cursor.sh remove NAME           remove a user-installed cursor theme
#   cursor.sh apply                 re-apply the saved theme to GTK, gsettings and Qt
#   cursor.sh generate [ARGS]       write the demiarch Xcursor theme from the matugen palette (#517)
#   cursor.sh pack ...              custom demiarch-cursor packs (#519); cursor.sh pack --help lists the commands
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
if [[ ${1:-} == generate ]]; then
  shift
  exec bash "$here/cursor-theme-gen.sh" "$@"
fi
if command -v python3 >/dev/null && [[ -f $here/cursor-settings.py ]]; then
  if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
    # Open this panel as a page of the combined Settings window (#661).
    unset DEMIARCH_ROFI_ANCHOR
    exec python3 "$here/settings-window.py" cursor
  fi
  exec python3 "$here/cursor-settings.py" "$@"
fi
echo "cursor.sh: python3 or cursor-settings.py is missing, so Cursor settings cannot open" >&2
exit 1
