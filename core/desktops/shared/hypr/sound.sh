#!/usr/bin/env bash
# demiArch Sound launcher (demiArch #122).
#
# Opens the native Python + GTK3 Sound window (sound.py) backed by pactl / PipeWire.
# From the bar: sound.sh --anchor southeast  (corner panel, click-outside to close).
# From the Settings Hub, the app launcher, or Super+A: a normal floating window.
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Sound" "$1" || true; }
die() { echo "sound.sh: $*" >&2; notify "$*"; exit 1; }

# shellcheck source=core/desktops/shared/hypr/bar-panel.sh
source "$here/bar-panel.sh"
bar_panel_prepare sound "$@"

if command -v python3 >/dev/null && [[ -f $here/sound.py ]]; then
  exec python3 "$here/sound.py" "$@"
fi
die "python3 or sound.py is missing, so the Sound window cannot open"
