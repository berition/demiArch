#!/usr/bin/env bash
# demiArch Bluetooth launcher (demiArch #122).
#
# Opens the native Python + GTK3 Bluetooth window (bluetooth.py) backed by bluetoothctl.
# From the bar: bluetooth.sh --anchor southeast  (corner panel, click-outside to close).
# From the Settings Hub or the app launcher: a normal floating window.
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")

notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u critical "Bluetooth" "$1" || true; }
die() { echo "bluetooth.sh: $*" >&2; notify "$*"; exit 1; }

# shellcheck source=core/desktops/shared/hypr/bar-panel.sh
source "$here/bar-panel.sh"
bar_panel_prepare bluetooth "$@"

# No arguments opens the Bluetooth page of the combined Settings window (#661).
# The bar still opens the corner popup with --anchor. --dump stays headless.
if (( $# == 0 )) && [[ -f $here/settings-window.py ]] && command -v python3 >/dev/null; then
  unset DEMIARCH_ROFI_ANCHOR
  exec python3 "$here/settings-window.py" bluetooth
fi

if command -v python3 >/dev/null && [[ -f $here/bluetooth.py ]]; then
  exec python3 "$here/bluetooth.py" "$@"
fi
die "python3 or bluetooth.py is missing, so the Bluetooth window cannot open"
