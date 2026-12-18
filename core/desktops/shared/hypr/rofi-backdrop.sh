#!/usr/bin/env bash
# Starts the rofi backdrop watcher (rofi-backdrop.py, demiArch #29) if it is not running yet.
# autostart.lua starts it at login; the launcher, power, settings and display scripts call this
# before they open rofi, so it also runs after an update without logging in again. The watcher
# holds a lock, so starting it twice does nothing.
here=$(dirname "$(readlink -f "$0")")
[[ -f $here/rofi-backdrop.py ]] && command -v python3 >/dev/null 2>&1 || exit 0
# Its own session, and without the caller's lock (fd 9), so it never holds a menu lock open.
setsid python3 "$here/rofi-backdrop.py" >/dev/null 2>&1 9>&- &
exit 0
