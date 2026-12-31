#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch Network Manager launcher (demiArch #50).
#
# Opens the native Python + GTK3 Network Manager window (network-manager.py) backed by
# NetworkManager (nmcli). Invoked from Waybar's network pill and the Settings Hub.
# From the bar: network-manager.sh --anchor southeast  (corner panel, click-outside to close).
# From the Settings Hub or the app launcher: a normal floating window.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")

notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u critical "Network Manager" "$1" || true; }
die() { echo "network-manager.sh: $*" >&2; notify "$*"; exit 1; }

# --dump is a headless CLI path and never toggles a bar panel.
if [[ ${1:-} != --dump ]]; then
  # shellcheck source=core/desktops/shared/hypr/bar-panel.sh
  source "$here/bar-panel.sh"
  bar_panel_prepare network-manager "$@"
fi

# No arguments opens the Network page of the combined Settings window (#661).
# The bar still opens the corner popup with --anchor. --dump stays headless.
if (( $# == 0 )) && [[ -f $here/settings-window.py ]] && command -v python3 >/dev/null; then
  unset DEMIARCH_ROFI_ANCHOR
  exec python3 "$here/settings-window.py" network
fi

if command -v python3 >/dev/null && [[ -f $here/network-manager.py ]]; then
  exec python3 "$here/network-manager.py" "$@"
fi
die "python3 or network-manager.py is missing, so the Network Manager window cannot open"
