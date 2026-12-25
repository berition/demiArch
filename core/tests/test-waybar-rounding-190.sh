#!/usr/bin/env bash
# Waybar corner rounding (#190): the pill corners that face into the screen use a circular 2px
# radius, the closest GTK 3 can draw to Hyprland's rounding = 7 with rounding_power = 10, and the
# inner cards, inset past that curve, are square. Hyprland layer rules get no rounding.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
css=$repo/desktops/shared/waybar/style.css
visuals=$repo/desktops/shared/hypr/visuals.lua
rules=$repo/desktops/shared/hypr/rules.lua

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

hyprland_squircle_ok() {
  grep -Eq '^[[:space:]]*rounding = 7,$' "$visuals" &&
    grep -Eq '^[[:space:]]*rounding_power = 10,$' "$visuals"
}

waybar_layer_rule_ok() {
  grep -q 'name = "bar-blur", match = { namespace = "\^(demiarch-bar(-top|-bottom)?|waybar)\$" }, blur = true' "$rules" &&
    ! grep -E 'layer_rule' "$rules" | grep -q 'rounding'
}

rule_radius() {
  sed -n "/^$1 {/,/^}/p" "$css" | sed -n 's/^  border-radius: \(.*\);$/\1/p'
}

outer_pills_ok() {
  local selector radii
  while IFS='|' read -r selector radii; do
    [[ $(rule_radius "$selector") == "$radii" ]] || return 1
  done <<'EOF'
window#waybar|2px
window#waybar\.demiarch-top \.modules-left|0 0 2px 0
window#waybar\.demiarch-top \.modules-center|0 0 2px 2px
window#waybar\.demiarch-top \.modules-right|0 0 0 2px
window#waybar\.demiarch-bottom \.modules-left|0 2px 0 0
window#waybar\.demiarch-bottom \.modules-right|2px 0 0 0
#workspaces button:first-child:last-child|2px 2px 0 0
#workspaces > button.active|2px 2px 0 0
EOF
  [[ $(sed -n '/^#workspaces button:first-child {/,/^}/p' "$css" |
    sed -n 's/^  border-top-left-radius: \(.*\);$/\1/p') == 2px ]] || return 1
  [[ $(sed -n '/^#workspaces button:last-child {/,/^}/p' "$css" |
    sed -n 's/^  border-top-right-radius: \(.*\);$/\1/p') == 2px ]]
}

grouped_pills_ok() {
  [[ $(rule_radius '#workspaces button') == '1px 1px 0 0' ]]
}

# Every corner radius in the bar stylesheet is 0, 1px or 2px. The tooltip and the tray
# context menus (#189) are separate popups, not bar pills.
no_rounder_corners_ok() {
  local bad
  bad=$(awk '
    /^tooltip \{$/ || /^menu,$/ { skip = 1 }
    skip && /^}/ { skip = 0; next }
    skip { next }
    /border(-[a-z]+)*-radius:/ {
      line = $0
      while (match(line, /[0-9.]+px/)) {
        value = substr(line, RSTART, RLENGTH - 2) + 0
        if (value > 2) print
        line = substr(line, RSTART + RLENGTH)
      }
    }
  ' "$css")
  [[ -z $bad ]]
}

# Inner cards and the Apps button: the last radius set on each is square.
inner_cards_square_ok() {
  local selector value
  for selector in '#custom-start' '#custom-settings' '#custom-date' '#custom-clock' '#custom-power' \
    '#custom-notifications' '#custom-window-title' '#custom-mode' '#tray'; do
    value=$(awk -v sel="$selector" '
      $0 == sel " {" || $0 == sel "," { on = 1; buf = "" }
      on { buf = buf $0 "\n" }
      on && /^}/ {
        if (buf ~ /radius:/) last = buf
        on = 0
      }
      END {
        n = split(last, lines, "\n")
        for (i = 1; i <= n; i++) if (lines[i] ~ /radius:/) print lines[i]
      }
    ' "$css")
    [[ -n $value ]] || return 1
    grep -Evq '^  border(-[a-z]+)*-radius: 0;$' <<< "$value" && return 1
  done
  grep -qx '  border-radius: 0;' <<< "$(awk '/^#workspaces \.workspace-label,$/ { on = 1 } on { print } on && /^}/ { exit }' "$css")"
}

gtk_parses_ok() {
  python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null || return 0
  python3 - "$css" <<'PY'
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
errors = []
provider = Gtk.CssProvider()
provider.connect("parsing-error", lambda _p, _s, err: errors.append(err.message))
provider.load_from_path(sys.argv[1])
if errors:
    print("\n".join(errors), file=sys.stderr)
sys.exit(1 if errors else 0)
PY
}

check "Hyprland windows still use rounding = 7 and rounding_power = 10" hyprland_squircle_ok
check "the Waybar layer rule blurs the bar and sets no rounding" waybar_layer_rule_ok
check "pill corners facing into the screen use the 2px radius (#190)" outer_pills_ok
check "grouped workspace pills use 1px where they face a neighbour (#190)" grouped_pills_ok
check "no bar corner is rounder than 2px (#190)" no_rounder_corners_ok
check "inner cards are square, concentric with the 2px outer corners (#190)" inner_cards_square_ok
check "the Waybar stylesheet parses as GTK 3 CSS" gtk_parses_ok

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
