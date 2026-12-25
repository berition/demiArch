#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# Rofi corner anchoring (demiArch #51): keyboard shortcuts open the rofi menus centred, the
# Waybar corner buttons open them in their corner with "--anchor", and the placement is a
# rofi -theme-str that sits flush in the true screen corner over the bar, with edge-adaptive
# rounding and the borders on the screen-touching sides hidden, while the backdrop still
# closes rofi on a click outside. Bottom-anchored menus (south, southwest, southeast) also
# lay out bottom-up with the search bar at the bottom (#105).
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
# Mock rofi: logs its arguments and the corner passed on in DEMIARCH_ROFI_ANCHOR, and
# answers nothing (as Escape does), unless $MOCK/answers has a line, which it picks.
cat > /dev/null
printf '%s\n' "$*" >> "$MOCK/rofi-args"
printf '%s\0' "$@" > "$MOCK/rofi-argv"
printf '%s\n' "${DEMIARCH_ROFI_ANCHOR-unset}" >> "$MOCK/rofi-env"
# Whether the backdrop handoff marker (#196) exists while this rofi runs.
if [[ -e ${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$(id -u) ]]; then echo yes; else echo no; fi >> "$MOCK/rofi-handoff"
if [[ -s $MOCK/answers ]]; then head -n 1 "$MOCK/answers"; exit 0; fi
exit 1
MOCKROFI
chmod +x "$work/bin/rofi"
system_path=$PATH
PATH=$work/bin:$PATH
export PATH

# run SCRIPT ARGS...: run an installed menu script with a fresh mock log; sets $args.
run() {
  : > "$MOCK/rofi-args"
  rm -f "$MOCK/rofi-argv"
  : > "$MOCK/rofi-env"
  rm -f "$MOCK/answers"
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

# The anchor becomes a placement flush in the true screen corner, over the bar, with the
# borders on the screen-touching sides hidden.
height=$(sed 's://.*::' "$bar" | jq -r '.[0].height')
check "waybar: both bars are the same height, flush with the screen edges (no margins)" \
  '[[ $height == "$(sed "s://.*::" "$bar" | jq -r ".[1].height")" ]] && [[ $(sed "s://.*::" "$bar" | jq "[.[].\"margin-top\", .[].\"margin-bottom\"] | add") == 0 ]]'
run launcher.sh --anchor southwest
check "launcher --anchor southwest: true bottom-left corner (down by the bar height), only the top right corner rounded, bottom and left borders hidden" \
  '[[ $args == "-show drun -no-click-to-exit -theme-str window { location: southwest; anchor: southwest; x-offset: 0; y-offset: $height; border-radius: 0 7px 0 0; border: 3px 3px 0 0; } mainbox { children: [ listview, inputbar ]; } listview { reverse: true; fixed-height: true; } inputbar { margin: 0 2px 10px 2px; }" ]]'
run settings.sh --anchor northwest
check "settings --anchor northwest: true top-left corner (up by the bar height), only the bottom right corner rounded, top and left borders hidden, keeps its own size theme" \
  '[[ $args == *" -no-click-to-exit -theme-str window { location: northwest; anchor: northwest; x-offset: 0; y-offset: -$height; border-radius: 0 0 7px 0; border: 0 3px 3px 0; } -theme-str window { width: 420px;"* ]]'
run power.sh --anchor northeast
check "power --anchor northeast: true top-right corner (up by the bar height), only the bottom left corner rounded, top and right borders hidden, keeps its own size theme" \
  '[[ $args == *" -no-click-to-exit -theme-str window { location: northeast; anchor: northeast; x-offset: 0; y-offset: -$height; border-radius: 0 0 0 7px; border: 0 0 3px 3px; } -theme-str window { width: 280px;"* ]]'
run power.sh --anchor=southeast
check "power --anchor=southeast: the --anchor=CORNER form works too, true bottom-right corner, only the top left corner rounded, bottom and right borders hidden" \
  '[[ $args == *"-no-click-to-exit -theme-str window { location: southeast; anchor: southeast; x-offset: 0; y-offset: $height; border-radius: 7px 0 0 0; border: 3px 0 0 3px; }"* ]]'
run power.sh --anchor north
check "power --anchor north: flush with the true top edge, both bottom corners rounded, top border hidden" \
  '[[ $args == *"location: north; anchor: north; x-offset: 0; y-offset: -$height; border-radius: 0 0 7px 7px; border: 0 3px 3px 3px;"* ]]'
run power.sh --anchor south
check "power --anchor south: flush with the true bottom edge, both top corners rounded, bottom border hidden" \
  '[[ $args == *"location: south; anchor: south; x-offset: 0; y-offset: $height; border-radius: 7px 7px 0 0; border: 3px 3px 0 3px;"* ]]'
run power.sh --anchor east
check "power --anchor east: flush with the right edge, both left corners rounded, right border hidden, no vertical offset" \
  '[[ $args == *"location: east; anchor: east; x-offset: 0; y-offset: 0; border-radius: 7px 0 0 7px; border: 3px 0 3px 3px;"* ]]'
run power.sh --anchor west
check "power --anchor west: flush with the left edge, both right corners rounded, left border hidden, no vertical offset" \
  '[[ $args == *"location: west; anchor: west; x-offset: 0; y-offset: 0; border-radius: 0 7px 7px 0; border: 3px 3px 3px 0;"* ]]'
no_px_offsets() {
  # A negative offset must be a plain number: rofi reads -44px as a huge unsigned number.
  local a
  for a in northwest northeast southwest southeast north south east west; do
    run power.sh --anchor "$a"
    [[ $args == *"-no-click-to-exit -theme-str"* && ! $args =~ offset:\ -[0-9]+px ]] || return 1
  done
}
check "true corner: every anchored menu runs with -no-click-to-exit, and no negative offset has a px unit" no_px_offsets
run launcher.sh --anchor bogus
check "launcher: an unknown anchor is ignored and the drawer opens centred" '[[ $args == "-show drun" ]]'
settings_list=$(bash "$installed/settings.sh" list 2>&1)
check "settings: list still works (the anchor parsing leaves other arguments alone)" \
  'grep -q "display-settings" <<< "$settings_list"'
run settings.sh --anchor northwest list
check "settings: list with --anchor does not open rofi" '[[ -z $args ]]'
centred_unchanged() {
  local s
  for s in launcher.sh settings.sh power.sh; do
    run "$s"
    [[ $args != *border-radius* && $args != *border:* && $args != *click-to-exit* && $args != *offset* ]] || return 1
  done
  grep -q "border-radius:    7px;" "$shared/rofi/theme.rasi" && grep -q "border:           3px;" "$shared/rofi/theme.rasi"
}
check "centred: a keybind launch gets no border, border-radius, offset or click-to-exit override, so the theme's 7px corners and 3px border on all sides stay" centred_unchanged

# The placement follows the bar height in config.jsonc.
sed -i 's/"height": 44/"height": 50/' "$desk/waybar/config.jsonc"
run launcher.sh --anchor southwest
bottom50=$args
run settings.sh --anchor northwest
check "true corner: a different bar height (50) moves bottom menus down by 50 and top menus up by 50" \
  '[[ $bottom50 == *"y-offset: 50;"* && $args == *"y-offset: -50;"* ]]'
sed -i 's/"height": 50/"height": 44/' "$desk/waybar/config.jsonc"

# rofi itself accepts the generated placement, negative offset included.
real_rofi=""
for d in $(tr ':' '\n' <<< "$system_path"); do
  [[ -n $d && $d != "$work/bin" && -x $d/rofi ]] && head -c 4 "$d/rofi" | grep -q ELF && { real_rofi=$d/rofi; break; }
done
if [[ -n $real_rofi ]]; then
  rofi_accepts() {
    local a ts out want got help_text
    for a in northwest northeast southwest southeast north south east west; do
      run power.sh --anchor "$a"
      # The placement -theme-str is the one with "location:"; for south anchors it comes after
      # the menu's own size -theme-str (#105).
      [[ $args == *"-theme-str window { location:"* ]] && ts="window { location:${args#*-theme-str window \{ location:}"
      ts=${ts%% -theme-str*}
      out=$("$real_rofi" -dump-theme -theme-str "$ts" 2>&1) || return 1
      [[ $out != *WARNING* && $out != *4294967* ]] || return 1
      grep -q "location: *$a;" <<< "$out" && grep -q "anchor: *$a;" <<< "$out" || return 1
      grep -q 'x-offset: *0;' <<< "$out" || return 1
      want=$(grep -o 'y-offset: [^;]*' <<< "$ts" | sed 's/y-offset: //')
      grep -Eq "y-offset: *$want;" <<< "$out" || { echo "  $a: y-offset $want not parsed: $(grep 'y-offset' <<< "$out" | tr '\n' ' ')"; return 1; }
      # The per-corner border-radius and per-side border rofi parsed match the ones passed
      # (rofi prints 0 as 0px and may drop trailing zero corners when it dumps the theme).
      local prop
      for prop in border-radius border; do
        want=$(grep -o "[{;] *$prop: [^;]*" <<< "$ts" | head -n 1 | sed "s/.*$prop: //; s/\\b\\([0-9]\\+\\)\\b/\\1px/g" | tr -s ' ')
        got=$(sed -n '/^window {/,/^}/p' <<< "$out" | grep "^ *$prop:" | tail -n 1 | sed "s/.*$prop: //; s/ *;.*//" | tr -s ' ' | sed 's/^ //; s/ $//')
        [[ -n $want && ( $got == "$want" || "$want" == "$got "* ) ]] || { echo "  $a: $prop want '$want', rofi parsed '$got'"; return 1; }
      done
    done
    # Captured first: rofi -help exits non-zero, and grep -q can stop reading early, so a
    # pipe would fail under pipefail even when the option is listed.
    help_text=$("$real_rofi" -help 2>&1 || true)
    grep -qF -- '-[no-]click-to-exit' <<< "$help_text"
  }
  check "rofi: accepts the placement -theme-str for every anchor (offsets, per-corner border-radius, per-side border) and knows -no-click-to-exit" rofi_accepts
else
  echo "skip rofi is not installed: placement parsing not checked with rofi"
fi

# Bottom-up layout for bottom-anchored menus (demiArch #105): the search bar moves below the
# list, the list fills from the bottom (also when filtered), and the inputbar's outer margin
# moves to the bottom edge. Centred, north-anchored and side-anchored menus keep theme.rasi's
# top-down layout (mainbox children inputbar, listview; fixed-height false; margin 10px 2px 0 2px).
bottom_up='mainbox { children: [ listview, inputbar ]; } listview { reverse: true; fixed-height: true; } inputbar { margin: 0 2px 10px 2px; }'
south_bottom_up() {
  local s a
  for s in launcher.sh settings.sh power.sh; do
    for a in south southwest southeast; do
      run "$s" --anchor "$a"
      [[ $args == *"-no-click-to-exit -theme-str window { location: $a;"*"border: "*"} $bottom_up"* ]] || { echo "  $s --anchor $a: $args"; return 1; }
      run "$s" --anchor="$a"
      [[ $args == *"} $bottom_up"* ]] || { echo "  $s --anchor=$a: $args"; return 1; }
    done
  done
}
check "bottom-up: south, southwest and southeast anchors put the search bar at the bottom and fill the list from the bottom (#105)" south_bottom_up

# For settings and power the placement comes after their own -theme-str, whose
# "fixed-height: false" would otherwise win over the bottom-up "fixed-height: true".
south_after_own_theme() {
  local s a
  for s in settings.sh power.sh; do
    for a in south southwest southeast; do
      run "$s" --anchor "$a"
      [[ $args == *"fixed-height: false; }"*" -no-click-to-exit -theme-str window { location: $a;"* ]] || { echo "  $s --anchor $a: $args"; return 1; }
    done
  done
}
check "bottom-up: settings and power pass the south placement after their own -theme-str, so fixed-height true wins (#105)" south_after_own_theme

no_bottom_up_elsewhere() {
  local s a arg
  for s in launcher.sh settings.sh power.sh; do
    for a in "" center north northwest northeast east west; do
      if [[ -z $a ]]; then run "$s"; else run "$s" --anchor "$a"; fi
      for arg in reverse 'children: [ listview' 'margin: 0 2px 10px' 'fixed-height: true'; do
        [[ $args != *"$arg"* ]] || { echo "  $s --anchor ${a:-none}: $args"; return 1; }
      done
    done
  done
  grep -q 'children: \[ inputbar, listview \];' "$shared/rofi/theme.rasi" \
    && grep -q 'fixed-height: false;' "$shared/rofi/theme.rasi" \
    && grep -q 'margin:           10px 2px 0 2px;' "$shared/rofi/theme.rasi"
}
check "bottom-up: the centred launcher and menus and the north, northwest, northeast, east and west anchors get no bottom-up override (#105)" no_bottom_up_elsewhere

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
  for d in floating tiling; do
    grep -q 'shared/hypr/rofi-anchor.sh:hypr/rofi-anchor.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
}
check "profiles: rofi-anchor.sh is linked into ~/.config/hypr in Floating and Tiling" links_ok
check "shellcheck: the anchor helper and the menu scripts are clean" \
  '(cd "$repo/.." && shellcheck -S warning core/desktops/shared/hypr/rofi-anchor.sh core/desktops/shared/hypr/launcher.sh core/desktops/shared/hypr/settings.sh core/desktops/shared/hypr/power.sh)'

# Rofi selection highlight (demiArch #91): the selected row of every rofi menu is the Waybar
# pill accent, an opaque primary-to-tertiary gradient with dark surface-colored text. rofi
# 1.7.5 never draws a gradient set as background-color, so the gradient is the row's
# background-image, over a solid primary background-color that keeps the row bright while an
# older colors.rasi (30% selected gradient) is still in place until matugen rewrites it.
rofi_dir=$shared/rofi
rofi_template=$shared/matugen/templates/rofi.rasi

selected_row_accent() {
  local sel text icon
  sel=$(sed -n '/^element selected {/,/^}/p' "$rofi_dir/theme.rasi")
  [[ $sel == *'background-color: @primary;'* && $sel == *'background-image: @selected;'* ]] || return 1
  text=$(sed -n '/^element-text selected {/,/^}/p' "$rofi_dir/theme.rasi")
  [[ $text == *'text-color:       @surface;'* && $text == *'background-color: transparent;'* ]] || return 1
  icon=$(sed -n '/^element-icon selected {/,/^}/p' "$rofi_dir/theme.rasi")
  [[ $icon == *'background-color: transparent;'* ]] || return 1
  # surface (the dark text color) is defined for both the first-run palette and matugen.
  grep -Eq '^[[:space:]]*surface:' "$rofi_dir/colors.rasi" && grep -Eq '^[[:space:]]*surface:' "$rofi_template"
}
check "selection: the selected row draws the @selected gradient as background-image over @primary, with @surface text (#91)" \
  selected_row_accent

# selected is an opaque gradient with literal colors (no 8-digit alpha colors, no @refs).
opaque_selected_gradient() {
  local f line
  for f in "$rofi_dir/colors.rasi" "$rofi_template"; do
    line=$(grep -E '^[[:space:]]*selected:' "$f") || return 1
    [[ $line =~ ^[[:space:]]*selected:[[:space:]]*linear-gradient\( ]] || return 1
    [[ $line != *set_alpha* && $line != *hex_alpha* && $line != *@* ]] || return 1
    ! grep -Eq '#[0-9a-fA-F]{8}([^0-9a-fA-F]|$)' <<< "$line" || return 1
  done
  grep -Eq '^[[:space:]]*selected:[[:space:]]*linear-gradient\(45deg, #[0-9a-fA-F]{6}, #[0-9a-fA-F]{6}\);' "$rofi_dir/colors.rasi"
}
check "selection: colors.rasi and the matugen rofi template define selected as an opaque linear-gradient (#91)" \
  opaque_selected_gradient

# The menus' -theme-str overrides (placement, size, prompt) do not restyle the selected row.
menus_keep_selection() {
  ! grep -Eq 'element(-text|-icon)?[^{]*selected[^{]*\{' "$hypr/launcher.sh" "$hypr/settings.sh" "$hypr/power.sh" \
    "$hypr/rofi-anchor.sh" "$rofi_dir/config.rasi"
}
check "selection: the launcher, settings, power and anchor overrides leave the selected row to theme.rasi" \
  menus_keep_selection

if [[ -n $real_rofi ]]; then
  # rofi -dump-theme exits 0 even when the theme fails to parse, so stderr must be empty too.
  rofi_parses_selection() {
    local h=$work/parse-home colors out err rc
    mkdir -p "$h/.config/rofi"
    cp "$rofi_dir/theme.rasi" "$rofi_dir/config.rasi" "$h/.config/rofi/"
    for colors in "$rofi_dir/colors.rasi" "$work/legacy-colors.rasi"; do
      cp "$colors" "$h/.config/rofi/colors.rasi"
      err=$work/parse.err
      out=$(HOME=$h XDG_CONFIG_HOME=$h/.config "$real_rofi" -dump-theme 2>"$err"); rc=$?
      (( rc == 0 )) && [[ ! -s $err ]] || { echo "  rofi -dump-theme rc=$rc: $(cat "$err")"; return 1; }
      grep -A3 '^element selected {' <<< "$out" | grep -q 'background-image: var(selected);' || return 1
      grep -A3 '^element selected {' <<< "$out" | grep -q 'background-color: var(primary);' || return 1
    done
  }
  # An older install's colors.rasi, as shipped before #91.
  sed -E 's/^([[:space:]]*selected:[[:space:]]*linear-gradient\(45deg, )(#[0-9a-fA-F]{6}), (#[0-9a-fA-F]{6})\);/\1\24d, \34d);/' \
    "$rofi_dir/colors.rasi" > "$work/legacy-colors.rasi"
  check "selection: rofi parses the theme with empty stderr, with the new and the older 30% colors.rasi (#91)" \
    'grep -q "4d, .*4d);" "$work/legacy-colors.rasi" && rofi_parses_selection'
else
  echo "skip rofi is not installed: selection theme parsing not checked with rofi"
fi

if [[ -n $real_rofi ]]; then
  # rofi -dump-theme exits 0 even when the theme fails to parse, so stderr must be empty too.
  # Each menu's generated arguments are replayed on the installed theme, so the later
  # -theme-str of settings and power is merged the way rofi merges it when they run.
  rofi_parses_bottom_up() {
    local h=$work/bottom-home s a err rc out want_children want_reverse want_fixed
    local -a argv
    mkdir -p "$h/.config/rofi"
    cp "$rofi_dir/theme.rasi" "$rofi_dir/config.rasi" "$rofi_dir/colors.rasi" "$h/.config/rofi/"
    for s in launcher.sh settings.sh power.sh; do
      for a in "" center south southwest southeast north northwest northeast east west; do
        if [[ -z $a ]]; then run "$s"; else run "$s" --anchor "$a"; fi
        mapfile -d '' argv < "$MOCK/rofi-argv"
        err=$work/bottom.err
        out=$(HOME=$h XDG_CONFIG_HOME=$h/.config "$real_rofi" -dump-theme "${argv[@]}" 2>"$err"); rc=$?
        (( rc == 0 )) && [[ ! -s $err ]] || { echo "  $s --anchor ${a:-none}: rofi -dump-theme rc=$rc: $(cat "$err")"; return 1; }
        case $a in
          south|southwest|southeast) want_children='"listview","inputbar"'; want_reverse=true; want_fixed=true
            sed -n '/^inputbar {/,/^}/p' <<< "$out" | grep -Eq '^ *margin: *0px 2px 10px( 2px)? *;' || { echo "  $s --anchor $a: inputbar margin not mirrored"; return 1; } ;;
          *) want_children='"inputbar","listview"'; want_reverse=false; want_fixed=false
            sed -n '/^inputbar {/,/^}/p' <<< "$out" | grep -Eq '^ *margin: *10px 2px 0px( 2px)? *;' || { echo "  $s --anchor ${a:-none}: inputbar margin changed"; return 1; } ;;
        esac
        sed -n '/^mainbox {/,/^}/p' <<< "$out" | grep -qF "children: [ $want_children ];" || { echo "  $s --anchor ${a:-none}: mainbox children"; return 1; }
        sed -n '/^listview {/,/^}/p' <<< "$out" | grep -Eq "^ *fixed-height: *$want_fixed;" || { echo "  $s --anchor ${a:-none}: fixed-height not $want_fixed"; return 1; }
        if [[ $want_reverse == true ]]; then
          sed -n '/^listview {/,/^}/p' <<< "$out" | grep -Eq '^ *reverse: *true;' || { echo "  $s --anchor $a: reverse not true"; return 1; }
        else
          ! sed -n '/^listview {/,/^}/p' <<< "$out" | grep -Eq '^ *reverse: *true;' || { echo "  $s --anchor ${a:-none}: reverse true"; return 1; }
        fi
      done
    done
  }
  check "bottom-up: rofi parses every menu's generated arguments with exit 0 and empty stderr, and the merged theme is bottom-up only for south anchors (#105)" rofi_parses_bottom_up
else
  echo "skip rofi is not installed: bottom-up theme parsing not checked with rofi"
fi

# Update channel menu from a corner menu (demiArch #167).
unset DEMIARCH_ROFI_ANCHOR
chan_log() { grep -- "-p Update channel:" "$MOCK/rofi-args"; }
run channel.sh
check "channel: opened on its own, the menu stays centred"   '[[ $args == *"-p Update channel:"* && $args != *location* && $args != *click-to-exit* ]]'
run channel.sh --anchor northwest
check "channel --anchor northwest: top-left corner, only the bottom right corner rounded, top and left borders hidden"   '[[ $args == *"-no-click-to-exit -theme-str window { location: northwest; anchor: northwest; x-offset: 0; y-offset: -$height; border-radius: 0 0 7px 0; border: 0 3px 3px 0; } -theme-str window { width: 420px;"* ]]'
run channel.sh --anchor southwest
check "channel --anchor southwest: bottom-left corner, bottom-up layout after its own size theme"   '[[ $args == *"-theme-str window { width: 420px;"*" -no-click-to-exit -theme-str window { location: southwest; anchor: southwest; x-offset: 0; y-offset: $height; border-radius: 0 7px 0 0; border: 3px 3px 0 0; } mainbox"* ]]'
DEMIARCH_ROFI_ANCHOR=southwest run channel.sh
check "channel: the app drawer's corner in DEMIARCH_ROFI_ANCHOR places the menu"   '[[ $args == *"location: southwest;"* ]]'
DEMIARCH_ROFI_ANCHOR=southwest run channel.sh --anchor center
check "channel: an explicit --anchor wins over DEMIARCH_ROFI_ANCHOR"   '[[ $args != *location* ]]'
out=$(bash "$installed/channel.sh" --anchor northwest current 2>&1)
check "channel: current still works with --anchor" '[[ $out == main || $out == staging ]]'
err=$(bash "$installed/channel.sh" bogus 2>&1 >/dev/null); rc=$?
check "channel: an unknown option is still refused" '[[ $rc != 0 && $err == *"unknown option bogus"* ]]'

# The Settings Hub passes its corner to the Update channel menu.
hub_picks_channel() {  # settings.sh [ARGS]: open the hub, pick Update channel
  local row
  row=$(bash "$installed/settings.sh" list | awk -F'\t' '$1 == "update-channel" { print NR - 1; exit }')
  : > "$MOCK/rofi-args"
  printf '%s\n' "$row" > "$MOCK/answers"
  bash "$installed/$1" "${@:2}" >/dev/null 2>&1
  args=$(chan_log)
}
hub_picks_channel settings.sh --anchor northwest
check "settings hub --anchor northwest: Update channel opens in the top-left corner"   '[[ $args == *"location: northwest;"* ]]'
hub_picks_channel settings.sh
check "settings hub opened centred: Update channel stays centred"   '[[ $args == *"-p Update channel:"* && $args != *location* ]]'

# The app drawer starts the desktop entry, "settings.sh launch update-channel".
run launcher.sh --anchor southwest
check "launcher --anchor southwest: apps started from the drawer get DEMIARCH_ROFI_ANCHOR=southwest"   '[[ $(cat "$MOCK/rofi-env") == southwest ]]'
run launcher.sh
check "launcher opened centred: apps started from the drawer get DEMIARCH_ROFI_ANCHOR=center"   '[[ $(cat "$MOCK/rofi-env") == center ]]'
: > "$MOCK/rofi-args"; rm -f "$MOCK/answers"
DEMIARCH_ROFI_ANCHOR=southwest bash "$installed/settings.sh" launch update-channel >/dev/null 2>&1
args=$(chan_log)
check "app drawer --anchor southwest: Update channel from its desktop entry opens in the bottom-left corner"   '[[ $args == *"location: southwest;"* ]]'
: > "$MOCK/rofi-args"
DEMIARCH_ROFI_ANCHOR=center bash "$installed/settings.sh" launch update-channel >/dev/null 2>&1
args=$(chan_log)
check "app drawer opened centred: Update channel from its desktop entry stays centred"   '[[ $args == *"-p Update channel:"* && $args != *location* ]]'
# Backdrop handoff when switching to the Update channel menu (demiArch #196).
# The menu being left writes a marker, the backdrop stays up while it is fresh, and
# channel.sh removes it once the Update channel menu has closed.
handoff=$work/run/demiarch-rofi-handoff.$(id -u)
handoff_log() { tr '\n' ' ' < "$MOCK/rofi-handoff"; }
rm -f "$handoff"; : > "$MOCK/rofi-handoff"
hub_picks_channel settings.sh --anchor northwest
check "handoff: the Settings Hub marks the switch before the Update channel menu opens"   '[[ $(handoff_log) == "no yes " ]]'
check "handoff: the marker is gone after the Update channel menu closes"   '[[ ! -e $handoff ]]'
rm -f "$handoff"; : > "$MOCK/rofi-handoff"
DEMIARCH_ROFI_ANCHOR=southwest bash "$installed/settings.sh" launch update-channel >/dev/null 2>&1
check "handoff: the app drawer's Update channel entry marks the switch before the menu opens"   '[[ $(handoff_log) == "yes " ]]'
check "handoff: the marker from the app drawer is gone after the Update channel menu closes"   '[[ ! -e $handoff ]]'
rm -f "$handoff"; : > "$MOCK/rofi-handoff"
run channel.sh
check "handoff: opening the Update channel menu on its own leaves no marker"   '[[ $(handoff_log) == "no " && ! -e $handoff ]]'
: > "$handoff"
bash "$installed/channel.sh" current >/dev/null 2>&1
check "handoff: channel.sh current does not remove a marker"   '[[ -e $handoff ]]'
rm -f "$handoff"

check "handoff: the backdrop watcher keeps the backdrop up while the marker is fresh" 'PYTHONDONTWRITEBYTECODE=1 python3 - "$hypr/rofi-backdrop.py" "$work/run" <<'PY'
import importlib.util, os, sys, time
path, runtime = sys.argv[1], sys.argv[2]
os.environ["XDG_RUNTIME_DIR"] = runtime
spec = importlib.util.spec_from_file_location("rofi_backdrop", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
if not hasattr(mod, "handoff_pending"):
    sys.exit(1)
marker = os.path.join(runtime, f"demiarch-rofi-handoff.{os.getuid()}")
if os.path.exists(marker):
    os.unlink(marker)
if mod.handoff_pending():
    sys.exit(1)
open(marker, "w").close()
fresh = mod.handoff_pending()
old = time.time() - mod.HANDOFF_S - 1
os.utime(marker, (old, old))
stale = mod.handoff_pending()
os.unlink(marker)
sys.exit(0 if fresh and not stale else 1)
PY'

check "handoff: the backdrop stays through the gap and the marker, and hides once the marker is gone" 'PYTHONDONTWRITEBYTECODE=1 python3 - "$hypr/rofi-backdrop.py" "$work/run" <<'PY'
import importlib.util, os, sys, time
path, runtime = sys.argv[1], sys.argv[2]
os.environ["XDG_RUNTIME_DIR"] = runtime
spec = importlib.util.spec_from_file_location("rofi_backdrop", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
marker = os.path.join(runtime, f"demiarch-rofi-handoff.{os.getuid()}")
if os.path.exists(marker):
    os.unlink(marker)
state = {"open": True}
mod.rofi_pids = lambda: [1] if state["open"] else []
b = mod.Backdrop()
calls = []
def update(want):
    calls.append(want)
    b.shown = {0} if want else set()
b.update = update
b.poll()                      # rofi open: backdrop shown
state["open"] = False
b.poll()                      # just closed, no marker: held for the grace time
held_in_grace = b.shown == {0}
time.sleep(mod.GRACE_S + 0.05)
b.poll()                      # grace over, no marker: hidden
hidden_after_grace = b.shown == set()
state["open"] = True
b.poll()
state["open"] = False
b.poll()
open(marker, "w").close()
time.sleep(mod.GRACE_S + 0.05)
b.poll()                      # grace over, fresh marker: still held
held_by_marker = b.shown == {0}
os.unlink(marker)
b.poll()                      # marker gone: hidden
hidden_after_marker = b.shown == set()
sys.exit(0 if held_in_grace and hidden_after_grace and held_by_marker and hidden_after_marker else 1)
PY'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
