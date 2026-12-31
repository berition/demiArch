#!/usr/bin/env bash
# Waybar restart animation (#273): the bar opens and closes with a fade. The waybar layer rule
# names the fade style, the layer open/close animations keep the fade style, and the layer fades
# (fadeLayersIn/fadeLayersOut) are set explicitly and a little slower than Hyprland's defaults
# (1.79 and 1.39), so "bar.sh restart" during demiarch update eases the bars out and in.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
rules=$repo/desktops/shared/hypr/rules.lua
visuals=$repo/desktops/shared/hypr/visuals.lua
bar=$repo/desktops/shared/hypr/bar.sh

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# Print the value of a field on the hl.animation line for a leaf, e.g. anim_field layersIn style
anim_line() {
  grep -E "^hl\.animation\(\{ leaf = \"$1\"," "$visuals" || true
}
anim_field() {
  anim_line "$1" | sed -n "s/.*[^a-z_]$2 = \"\{0,1\}\([^\",}]*\)\"\{0,1\}.*/\1/p"
}

waybar_rule_fade_ok() {
  local rule
  rule=$(grep -E '^hl\.layer_rule\(\{ name = "bar-blur"' "$rules") || return 1
  [[ $rule == *'namespace = "^(demiarch-bar(-top|-bottom)?|waybar)$"'* && $rule == *'animation = "fade"'* ]] || return 1
  [[ $rule == *'blur = true'* && $rule == *'ignore_alpha = 0.3'* ]] || return 1
  # No other layer rule sets an animation style or turns layer animations off
  # (transparent fullscreen effect overlays disable compositor animations).
  local extra
  extra=$(grep -E '^hl\.layer_rule' "$rules" \
    | grep -Ev 'name = "(bar-blur|magic-lamp-overlay|cursor-trails-overlay)"' \
    | grep -E 'animation|no_anim' || true)
  [[ -z $extra ]]
}

animations_enabled_ok() {
  awk '/^  animations = \{$/ { on = 1; next } on && /^  \},$/ { exit } on' "$visuals" |
    grep -Eq '^[[:space:]]*enabled = true,$'
}

layer_styles_fade_ok() {
  [[ $(anim_field layersIn style) == fade && $(anim_field layersOut style) == fade ]]
}

layer_fades_softer_ok() {
  local leaf speed bezier enabled
  for leaf in fadeLayersIn fadeLayersOut; do
    [[ -n $(anim_line "$leaf") ]] || return 1
    enabled=$(anim_field "$leaf" enabled)
    speed=$(anim_field "$leaf" speed)
    bezier=$(anim_field "$leaf" bezier)
    [[ $enabled == true && $bezier == easeOutQuint ]] || return 1
    awk -v s="$speed" 'BEGIN { exit !(s > 1.79 && s <= 3.5) }' || return 1
  done
  grep -q '^hl\.curve("easeOutQuint", { type = "bezier"' "$visuals"
}

# The restart path the update uses still stops and starts the bar (so it closes and opens).
restart_path_ok() {
  grep -q 'signal_bar TERM' "$bar" && grep -q 'demiarch-bar' "$bar" &&
    grep -Eq '^[[:space:]]+restart\)$' "$bar" &&
    grep -q 'desktop_refresh_live_session' "$repo/tools/converge"
}

configs_parse_ok() {
  luac -p "$rules" && luac -p "$visuals"
}

check "the waybar layer rule fades the bar and keeps its blur (#273)" waybar_rule_fade_ok
check "Hyprland animations are enabled" animations_enabled_ok
check "layer open and close animations use the fade style (#273)" layer_styles_fade_ok
check "layer fades are set explicitly, eased out and slightly slower (#273)" layer_fades_softer_ok
check "bar.sh restart and the update's live refresh still restart the bar" restart_path_ok
check "rules.lua and visuals.lua parse as Lua" configs_parse_ok

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
