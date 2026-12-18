#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# Rofi corner anchoring (demiArch #51): keyboard shortcuts open the rofi menus centred, the
# Waybar corner buttons open them in their corner with "--anchor", and the placement is a
# rofi -theme-str that sits flush in the corner with edge-adaptive rounding (#59) and keeps the
# click-outside backdrop.
# Mock rofi, no Hyprland, no rofi window.
#
#   core/tests/test-rofi-anchor.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
shared=$repo/desktops/shared
hypr=$shared/hypr
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

# A copy of the shared desktop, linked the way it is installed (~/.config/hypr/x.sh is a link
# into shared/hypr), so the scripts resolve rofi-anchor.sh and waybar/config.jsonc as installed.
desk=$work/desktops/shared
mkdir -p "$desk" "$work/bin" "$work/home/.config/hypr" "$work/home/.config/waybar" "$work/run" "$work/mock"
cp -r "$shared/hypr" "$shared/settings-apps" "$shared/waybar" "$desk/"
for f in "$desk"/hypr/*.sh; do ln -s "$f" "$work/home/.config/hypr/"; done
ln -s "$desk/waybar/config.jsonc" "$work/home/.config/waybar/config.jsonc"
installed=$work/home/.config/hypr
export MOCK=$work/mock HOME=$work/home XDG_RUNTIME_DIR=$work/run XDG_CONFIG_HOME=$work/home/.config

cat > "$work/bin/rofi" <<'MOCKROFI'
#!/usr/bin/env bash
# Mock rofi: logs its arguments, answers nothing (as Escape does).
cat > /dev/null
printf '%s\n' "$*" >> "$MOCK/rofi-args"
exit 1
MOCKROFI
chmod +x "$work/bin/rofi"
system_path=$PATH
PATH=$work/bin:$PATH
export PATH

# run SCRIPT ARGS...: run an installed menu script with a fresh mock log; sets $args.
run() {
  : > "$MOCK/rofi-args"
  rm -f "$work/run"/*.lock
  bash "$installed/$1" "${@:2}" >/dev/null 2>&1
  args=$(cat "$MOCK/rofi-args" 2>/dev/null)
}

# Keyboard shortcuts stay centred.
binds_centred() {
  local f
  for f in binds.lua mode-common.lua; do
    ! grep -q -- '--anchor' "$hypr/$f" || return 1
  done
  grep -q 'launcher.sh"' "$hypr/binds.lua" && grep -q 'power.sh"' "$hypr/binds.lua"
}
check "keybinds: Super+Space, Super+R and Super+Escape call the menus without --anchor" binds_centred

run launcher.sh
check "launcher: without --anchor (keybind) rofi gets no placement override, so the theme's centre stays" \
  '[[ $args == "-show drun" ]]'
run settings.sh
check "settings hub: without --anchor rofi gets no placement override" \
  '[[ $args == *"-p Settings"* && $args != *location* && $args != *anchor:* ]]'
run power.sh
check "power menu: without --anchor (Super+Escape) rofi gets no placement override" \
  '[[ $args == *"-p Power"* && $args != *location* && $args != *anchor:* ]]'
run launcher.sh --anchor center
check "launcher: --anchor center is the same as no anchor" '[[ $args == "-show drun" ]]'

# Waybar buttons pass the matching corner.
bar=$shared/waybar/config.jsonc
strip='sed "s://.*::"'
check "waybar: bottom-left Apps button (custom/start) opens launcher.sh --anchor southwest" \
  'sed "s://.*::" "$bar" | jq -e ".[1][\"custom/start\"][\"on-click\"] == \"~/.config/hypr/launcher.sh --anchor southwest\"" >/dev/null'
check "waybar: top-left dA button (custom/settings) opens settings.sh --anchor northwest" \
  'sed "s://.*::" "$bar" | jq -e ".[0][\"custom/settings\"][\"on-click\"] == \"~/.config/hypr/settings.sh --anchor northwest\"" >/dev/null'
check "waybar: top-right power button (custom/power) opens power.sh --anchor northeast" \
  'sed "s://.*::" "$bar" | jq -e ".[0][\"custom/power\"][\"on-click\"] == \"~/.config/hypr/power.sh --anchor northeast\"" >/dev/null'
other_clicks_not_rofi() {
  # Every click action on the bars that starts a rofi menu script passes an --anchor.
  local clicks
  clicks=$(sed 's://.*::' "$bar" | jq -r '.. | objects | to_entries[] | select(.key | startswith("on-click")) | .value')
  ! grep -E '(launcher|settings|power)\.sh' <<< "$clicks" | grep -v -- '--anchor' | grep -q .
}
check "waybar: every click action that opens a rofi menu passes an --anchor" other_clicks_not_rofi

# The anchor becomes a placement flush in the corner (#59), with no bar-height offset.
height=$(sed 's://.*::' "$bar" | jq -r '.[0].height')
check "waybar: both bars are the same height, flush with the screen edges (no margins)" \
  '[[ $height == "$(sed "s://.*::" "$bar" | jq -r ".[1].height")" ]] && [[ $(sed "s://.*::" "$bar" | jq "[.[].\"margin-top\", .[].\"margin-bottom\"] | add") == 0 ]]'
run launcher.sh --anchor southwest
check "launcher --anchor southwest: flush bottom-left, only the top right corner rounded" \
  '[[ $args == "-show drun -theme-str window { location: southwest; anchor: southwest; x-offset: 0; y-offset: 0; border-radius: 0 7px 0 0; }" ]]'
run settings.sh --anchor northwest
check "settings --anchor northwest: flush top-left, only the bottom right corner rounded, keeps its own size theme" \
  '[[ $args == *" -theme-str window { location: northwest; anchor: northwest; x-offset: 0; y-offset: 0; border-radius: 0 0 7px 0; } -theme-str window { width: 420px;"* ]]'
run power.sh --anchor northeast
check "power --anchor northeast: flush top-right, only the bottom left corner rounded, keeps its own size theme" \
  '[[ $args == *" -theme-str window { location: northeast; anchor: northeast; x-offset: 0; y-offset: 0; border-radius: 0 0 0 7px; } -theme-str window { width: 280px;"* ]]'
run power.sh --anchor=southeast
check "power --anchor=southeast: the --anchor=CORNER form works too, flush bottom-right, only the top left corner rounded" \
  '[[ $args == *"location: southeast; anchor: southeast; x-offset: 0; y-offset: 0; border-radius: 7px 0 0 0;"* ]]'
run power.sh --anchor north
check "power --anchor north: flush with the top edge, both bottom corners rounded" \
  '[[ $args == *"location: north; anchor: north; x-offset: 0; y-offset: 0; border-radius: 0 0 7px 7px;"* ]]'
run power.sh --anchor south
check "power --anchor south: flush with the bottom edge, both top corners rounded" \
  '[[ $args == *"location: south; anchor: south; x-offset: 0; y-offset: 0; border-radius: 7px 7px 0 0;"* ]]'
run power.sh --anchor east
check "power --anchor east: flush with the right edge, both left corners rounded" \
  '[[ $args == *"location: east; anchor: east; x-offset: 0; y-offset: 0; border-radius: 7px 0 0 7px;"* ]]'
run power.sh --anchor west
check "power --anchor west: flush with the left edge, both right corners rounded" \
  '[[ $args == *"location: west; anchor: west; x-offset: 0; y-offset: 0; border-radius: 0 7px 7px 0;"* ]]'
flush_all() {
  local a
  for a in northwest northeast southwest southeast north south east west; do
    run power.sh --anchor "$a"
    [[ $args == *"x-offset: 0; y-offset: 0; border-radius:"* && $args != *"$height;"* ]] || return 1
  done
}
check "flush: no anchored placement offsets the menu by the bar height ($height) any more" flush_all
run launcher.sh --anchor bogus
check "launcher: an unknown anchor is ignored and the drawer opens centred" '[[ $args == "-show drun" ]]'
settings_list=$(bash "$installed/settings.sh" list 2>&1)
check "settings: list still works (the anchor parsing leaves other arguments alone)" \
  'grep -q "display-settings" <<< "$settings_list"'
run settings.sh --anchor northwest list
check "settings: list with --anchor does not open rofi" '[[ -z $args ]]'
run launcher.sh
check "centred: a keybind launch gets no border-radius override, so the theme's 7px on all corners stays" \
  '[[ $args != *border-radius* ]] && grep -q "border-radius:    7px;" "$shared/rofi/theme.rasi"'

# The placement no longer depends on the bar height in config.jsonc.
sed -i 's/"height": 44/"height": 50/' "$desk/waybar/config.jsonc"
run launcher.sh --anchor southwest
check "flush: a different bar height (50) still gives no offset" \
  '[[ $args == *"y-offset: 0;"* && $args != *"50"* ]]'
sed -i 's/"height": 50/"height": 44/' "$desk/waybar/config.jsonc"

# rofi itself accepts the generated placement, negative offset included.
real_rofi=""
for d in $(tr ':' '\n' <<< "$system_path"); do
  [[ -n $d && $d != "$work/bin" && -x $d/rofi ]] && head -c 4 "$d/rofi" | grep -q ELF && { real_rofi=$d/rofi; break; }
done
if [[ -n $real_rofi ]]; then
  rofi_accepts() {
    local a ts out
    for a in northwest northeast southwest southeast north south east west; do
      run power.sh --anchor "$a"
      ts=${args#*-theme-str }
      ts=${ts%% -theme-str*}
      out=$("$real_rofi" -dump-theme -theme-str "$ts" 2>&1) || return 1
      [[ $out != *WARNING* && $out != *4294967* ]] || return 1
      grep -q "location: *$a;" <<< "$out" && grep -q "anchor: *$a;" <<< "$out" || return 1
      grep -q 'x-offset: *0;' <<< "$out" && grep -q 'y-offset: *0;' <<< "$out" || return 1
      # The per-corner border-radius rofi parsed matches the one passed (rofi prints 0 as 0px
      # and may drop trailing zero corners when it dumps the theme).
      want=$(grep -o 'border-radius: [^;]*' <<< "$ts" | sed 's/border-radius: //; s/\b\([0-9]\+\)\b/\1px/g' | tr -s ' ')
      got=$(grep '^ *border-radius:' <<< "$out" | head -n 1 | sed 's/.*border-radius: //; s/ *;.*//' | tr -s ' ' | sed 's/^ //; s/ $//')
      [[ -n $want && ( $got == "$want" || "$want" == "$got "* ) ]] || { echo "  $a: want '$want', rofi parsed '$got'"; return 1; }
    done
  }
  check "rofi: accepts the placement -theme-str for every anchor, flush offsets and per-corner border-radius included" rofi_accepts
else
  echo "skip rofi is not installed: placement parsing not checked with rofi"
fi

# Click-outside backdrop (PR #40) still used, and still the fullscreen top layer.
backdrop_kept() {
  local s
  for s in launcher.sh settings.sh power.sh; do
    grep -q 'rofi-backdrop.sh' "$hypr/$s" || return 1
  done
  grep -q 'set_exclusive_zone(window, -1)' "$hypr/rofi-backdrop.py" \
    && ! grep -q -- '--anchor' "$hypr/rofi-backdrop.py" "$hypr/rofi-backdrop.sh" \
    && ! grep -q 'fullscreen' "$hypr/rofi-anchor.sh"
}
check "backdrop: the menus still start rofi-backdrop.sh, and the backdrop is unchanged and placement-independent" backdrop_kept

# Installed by both profiles, and updates ship it.
links_ok() {
  local d
  for d in standard tiling; do
    grep -q 'shared/hypr/rofi-anchor.sh:hypr/rofi-anchor.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
}
check "profiles: rofi-anchor.sh is linked into ~/.config/hypr in Standard and Tiling" links_ok
check "shellcheck: the anchor helper and the menu scripts are clean" \
  '(cd "$repo/.." && shellcheck -S warning core/desktops/shared/hypr/rofi-anchor.sh core/desktops/shared/hypr/launcher.sh core/desktops/shared/hypr/settings.sh core/desktops/shared/hypr/power.sh)'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
