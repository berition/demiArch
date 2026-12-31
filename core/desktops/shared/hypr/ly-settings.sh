#!/usr/bin/env bash
# Login screen settings for ly (demiArch #140), opened from the dA Settings Hub (settings.sh).
# The window and every command are ly-settings.py, which checks and saves the settings.
#
#   ly-settings.sh                     the Login Screen settings window
#   ly-settings.sh status              every setting, one "key = value" line each
#   ly-settings.sh get KEY             one value
#   ly-settings.sh set KEY VALUE       change one setting
#   ly-settings.sh apply KEY=VALUE ... change several settings in one save
#   ly-settings.sh preset NAME         purple-gradient, solid-purple (the default), colormix, none
#   ly-settings.sh presets             the preset names
#   ly-settings.sh reset               back to the demiArch defaults
#   ly-settings.sh keys                the settings that can be changed
#   ly-settings.sh --dump              the current settings as JSON
#   ly-settings.sh preview --png OUT   save the login screen as a PNG image
#       [--frame N] [--config PATH] [--size WxH] [--cells COLSxROWS] [--highlight REGION]
#
#   --config PATH                      the ly config (default: $LY_CONFIG, else /etc/ly/config.ini)
#
# /etc/ly/config.ini belongs to root: when it is not writable, a change says to run it with
# sudo and exits 3. The window keeps changes pending until Apply, which becomes an inline
# password prompt; Discard restores the saved settings.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
if command -v python3 >/dev/null && [[ -f $here/ly-settings.py ]]; then
  if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
    # Open this panel as a page of the combined Settings window (#661).
    unset DEMIARCH_ROFI_ANCHOR
    exec python3 "$here/settings-window.py" login
  fi
  exec python3 "$here/ly-settings.py" "$@"
fi
echo "ly-settings.sh: python3 or ly-settings.py is missing, so the login screen settings cannot open" >&2
exit 1
