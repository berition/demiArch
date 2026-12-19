#!/usr/bin/env bash
# XWayland DPI: Xft.dpi follows the Hyprland monitor scale (demiArch #110).
# With xwayland.force_zero_scaling, XWayland apps draw at 1x unless the X11 DPI says otherwise.
# Steam on XWayland follows Xft.dpi (since its September 2025 client update), so Xft.dpi is set
# to round(96 * scale): 96 at 1x, 120 at 1.25x, 144 at 1.5x, 192 at 2x. The scale is the focused
# monitor's, or the first monitor's when none has focus.
#
# Run at Hyprland start (autostart.lua), after Display settings change a scale (display.sh),
# and before Steam starts (demiarch-steam). Does nothing, and never fails, without hyprctl, jq
# or xrdb, without DISPLAY, when hyprctl fails, when no monitor is reported, or when the scale
# is not a positive number.
set -uo pipefail

command -v hyprctl >/dev/null 2>&1 && command -v jq >/dev/null 2>&1 && command -v xrdb >/dev/null 2>&1 || exit 0
[[ -n ${DISPLAY:-} ]] || exit 0

monitors=$(hyprctl monitors -j 2>/dev/null) || exit 0
scale=$(jq -r 'if type == "array" then ([.[] | select(.focused == true)][0] // .[0] // empty) | .scale // empty else empty end' \
  <<<"$monitors" 2>/dev/null) || exit 0
[[ $scale =~ ^[0-9]+(\.[0-9]+)?$ ]] || exit 0
dpi=$(awk -v s="$scale" 'BEGIN { if (s + 0 > 0) printf "%d\n", int(96 * s + 0.5) }')
[[ -n $dpi ]] || exit 0
printf 'Xft.dpi: %s\n' "$dpi" | xrdb -merge >/dev/null 2>&1 || true
exit 0
