#!/usr/bin/env bash
# Looping border angle animation (#499): visuals.lua keeps the "loop" bezier
# ({ { 0, 0 }, { 0, 0 } }) and sets borderangle to enabled = true, speed = 33,
# bezier = "loop", style = "loop". Without style = "loop" Hyprland defaults the style to
# "once", so the gradient border turns once and stops instead of rotating continuously.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
visuals=$repo/desktops/shared/hypr/visuals.lua

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# Print the value of a field on the hl.animation line for a leaf, e.g. anim_field borderangle style
anim_line() {
  grep -E "^hl\.animation\(\{ leaf = \"$1\"," "$visuals" || true
}
anim_field() {
  anim_line "$1" | sed -n "s/.*[^a-z_]$2 = \"\{0,1\}\([^\",}]*\)\"\{0,1\}.*/\1/p"
}

loop_curve_ok() {
  grep -qF 'hl.curve("loop", { type = "bezier", points = { { 0, 0 }, { 0, 0 } } })' "$visuals"
}

borderangle_single_ok() {
  [[ $(anim_line borderangle | wc -l) -eq 1 ]]
}

borderangle_enabled_ok() {
  [[ $(anim_field borderangle enabled) == true ]]
}

borderangle_speed_ok() {
  [[ $(anim_field borderangle speed) == 33 ]]
}

borderangle_bezier_ok() {
  [[ $(anim_field borderangle bezier) == loop ]]
}

borderangle_style_ok() {
  [[ $(anim_field borderangle style) == loop ]]
}

configs_parse_ok() {
  luac -p "$visuals"
}

check "the loop bezier curve is kept (#499)" loop_curve_ok
check "borderangle is defined exactly once" borderangle_single_ok
check "borderangle is enabled" borderangle_enabled_ok
check "borderangle speed is 33 (#499)" borderangle_speed_ok
check "borderangle uses the loop bezier (#499)" borderangle_bezier_ok
check "borderangle style is loop so the rotation repeats (#499)" borderangle_style_ok
check "visuals.lua parses as Lua" configs_parse_ok

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
