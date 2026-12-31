#!/usr/bin/env bash
# Launch the native GTK3 demiArch Updater when a GUI display is present, falling back
# to the waybar updates.sh terminal flow otherwise.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
updater_py=$here/demiarch-updater.py
updates_sh=$here/../waybar/updates.sh
[[ -f $updates_sh ]] || updates_sh=${XDG_CONFIG_HOME:-$HOME/.config}/waybar/updates.sh

if [[ -n ${WAYLAND_DISPLAY:-}${DISPLAY:-} && -z ${DEMIARCH_UPDATER_TERMINAL:-} ]]; then
  if [[ -n ${DEMIARCH_UPDATER_BIN:-} ]]; then
    exec "$DEMIARCH_UPDATER_BIN" "$@"
  elif [[ -f $updater_py ]] && command -v python3 >/dev/null 2>&1; then
    # shellcheck source-path=SCRIPTDIR
    # shellcheck source=bar-panel.sh
    source "$here/bar-panel.sh"
    bar_panel_prepare updater "$@"
    exec python3 "$updater_py" "$@"
  fi
fi

exec "$updates_sh" update "$@"
