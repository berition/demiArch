# shellcheck shell=bash
# Shared menu runner for the native GTK3 + gtk-layer-shell menus (demiarch_menu.py):
# channel.sh, power.sh, settings.sh, titlebars.sh, notifications.sh and windows.sh.
# Source it after the caller sets menu_py=$here/demiarch_menu.py.
# DEMIARCH_MENU_BIN, when set, replaces the menu program (used by tests).

# run_menu ARGS...: run the menu program with ARGS, reading the rows from stdin.
# menu_py is set by the script that sources this file.
# shellcheck disable=SC2154
run_menu() {
  if [[ -n ${DEMIARCH_MENU_BIN:-} ]]; then
    "$DEMIARCH_MENU_BIN" "$@"
  else
    python3 "$menu_py" "$@"
  fi
}
