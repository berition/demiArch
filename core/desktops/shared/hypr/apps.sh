#!/usr/bin/env bash
# Apps manager: demiArch's optional integrated apps, opened from the dA Settings Hub
# (settings.sh) and the main launcher (demiArch #407). The window is the native GTK3 app
# apps-settings.py, which runs "demiarch apps" for every read and change.
#
#   apps.sh            the Apps window
#   apps.sh --focus assistant  the Apps window scrolled to Local AI assistant
#   apps.sh --dump     the app states as JSON (no display needed)
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
if command -v python3 >/dev/null && [[ -f $here/apps-settings.py ]]; then
  if (( $# == 0 )) && [[ -f $here/settings-window.py ]]; then
    # Open this panel as a page of the combined Settings window (#661).
    unset DEMIARCH_ROFI_ANCHOR
    exec python3 "$here/settings-window.py" apps
  fi
  exec python3 "$here/apps-settings.py" "$@"
fi
echo "apps.sh: python3 or apps-settings.py is missing, so the Apps window cannot open" >&2
exit 1
