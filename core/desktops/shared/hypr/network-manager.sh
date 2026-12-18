#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch Network Manager launcher (demiArch #50).
#
# Opens the native Python + GTK3 Network Manager window (network-manager.py) backed by
# NetworkManager (nmcli). Invoked from Waybar's network pill and the Settings Hub.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Network Manager" "$1" || true; }
die() { echo "network-manager.sh: $*" >&2; notify "$*"; exit 1; }

if command -v python3 >/dev/null && [[ -f $here/network-manager.py ]]; then
  exec python3 "$here/network-manager.py" "$@"
fi
die "python3 or network-manager.py is missing, so the Network Manager window cannot open"
