#!/usr/bin/env bash
# Move layout options saved in ~/.config/demiarch/hyprland-settings.json into
# ~/.config/demiarch/tiling-layout, so the tiling layout card's values are the ones that apply.
# Runs as root during converge (demiarch update included) and does the move as the account.
# Idempotent: a second run changes nothing.
set -uo pipefail
source "$DEMIARCH_ROOT/lib/common.sh"
source "$DEMIARCH_ROOT/lib/desktop.sh"

script=$DEMIARCH_ROOT/desktops/shared/hypr/hyprland-settings.py
[[ -f $script ]] || exit 0
command -v python3 >/dev/null 2>&1 || exit 0
[[ -n ${DEMIARCH_DRY_RUN:-} ]] && exit 0

user=$(config_user) || exit 0
home=$(config_home "$user") || exit 0
[[ -d $home ]] || exit 0

if [[ $EUID -eq 0 ]]; then
  user_home_as_account "$home/.config" env HOME="$home" XDG_CONFIG_HOME="$home/.config" \
    XDG_STATE_HOME="$home/.local/state" python3 "$script" migrate-tiling-layout \
    || warn "could not move saved layout options to the tiling layout settings"
else
  HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
    python3 "$script" migrate-tiling-layout \
    || warn "could not move saved layout options to the tiling layout settings"
fi
exit 0
