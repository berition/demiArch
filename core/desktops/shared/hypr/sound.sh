#!/usr/bin/env bash
# demiArch Sound launcher (demiArch #122).
#
# Opens the native Python + GTK3 Sound window (sound.py) backed by pactl / PipeWire.
# From the bar: sound.sh --anchor southeast  (corner panel, click-outside to close).
# From the Settings Hub, the app launcher, or Super+Alt+A: a normal floating window.
#
#   sound.sh cycle-output      Super+A: switch to the next audio output and say which one
#   sound.sh status            cards, active profiles, offered outputs, saved choice (#605)
#   sound.sh watch             output watcher started at login (#605)
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")

die() { echo "sound.sh: $*" >&2; notify "$*" critical; exit 1; }

# notify MESSAGE [URGENCY]: normal urgency unless the caller passes critical (errors, #417).
notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u "${2:-normal}" "Sound" "$1" || true; }

if [[ ${1:-} == status ]]; then
  command -v python3 >/dev/null && [[ -f $here/sound.py ]] || die "python3 or sound.py is missing"
  exec env PYTHONDONTWRITEBYTECODE=1 python3 "$here/sound.py" --status
fi
if [[ ${1:-} == watch ]]; then
  command -v python3 >/dev/null && [[ -f $here/sound.py ]] || exit 0
  exec env PYTHONDONTWRITEBYTECODE=1 python3 "$here/sound.py" watch
fi

if [[ ${1:-} == cycle-output ]]; then
  if command -v python3 >/dev/null && [[ -f $here/sound.py ]]; then
    if msg=$(PYTHONDONTWRITEBYTECODE=1 python3 "$here/sound.py" --cycle-output 2>&1); then
      notify "$msg"
      printf '%s\n' "$msg"
      exit 0
    fi
    die "${msg:-could not switch the audio output}"
  fi
  die "python3 or sound.py is missing, so the audio output cannot be switched"
fi
# shellcheck source=core/desktops/shared/hypr/bar-panel.sh
source "$here/bar-panel.sh"
bar_panel_prepare sound "$@"

# No arguments opens the Sound page of the combined Settings window (#661).
# The bar still opens the corner popup with --anchor.
if (( $# == 0 )) && [[ -f $here/settings-window.py ]] && command -v python3 >/dev/null; then
  unset DEMIARCH_ROFI_ANCHOR
  exec python3 "$here/settings-window.py" sound
fi

if command -v python3 >/dev/null && [[ -f $here/sound.py ]]; then
  exec python3 "$here/sound.py" "$@"
fi
die "python3 or sound.py is missing, so the Sound window cannot open"
