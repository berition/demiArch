#!/usr/bin/env bash
# Displays settings app and CLI (demiArch #289, replacing the rofi display menu from #27).
# Runs the automated Python unit & CLI integration suite against mock hyprctl/xrandr/xrdb.
#
#   core/tests/test-display.sh
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec python3 "$tests_directory/test-displays-app-289.py"
