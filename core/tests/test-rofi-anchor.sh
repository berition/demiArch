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

# Mock native GTK menu (demiarch_menu.py): logs its arguments, the corner passed on in
# DEMIARCH_ROFI_ANCHOR and whether the backdrop handoff marker (#196) exists, and answers
# nothing (as Escape does), unless $MOCK/answers has a line. A numeric answer is a 0-based
# row index into the rows it was given (the first tab field, the id, is printed).
cat > "$work/bin/menu-mock" <<'MOCKMENU'
#!/usr/bin/env bash
cat > "$MOCK/menu-rows"
printf '%s\n' "$*" >> "$MOCK/menu-args"
printf '%s\n' "${DEMIARCH_ROFI_ANCHOR-unset}" >> "$MOCK/menu-env"
if [[ -e ${XDG_RUNTIME_DIR:-/tmp}/demiarch-rofi-handoff.$(id -u) ]]; then echo yes; else echo no; fi >> "$MOCK/menu-handoff"
[[ -s $MOCK/answers ]] || exit 1
answer=$(head -n 1 "$MOCK/answers")
tail -n +2 "$MOCK/answers" > "$MOCK/answers.next" && mv "$MOCK/answers.next" "$MOCK/answers"
if [[ $answer =~ ^[0-9]+$ ]]; then
  sed -n "$(( answer + 1 ))p" "$MOCK/menu-rows" | cut -f1
else
  printf '%s\n' "$answer"
fi
MOCKMENU
chmod +x "$work/bin/menu-mock"
export DEMIARCH_MENU_BIN=$work/bin/menu-mock
system_path=$PATH
PATH=$work/bin:$PATH
export PATH

# run SCRIPT ARGS...: run an installed menu script with a fresh mock log; sets $args to the
# native menu's arguments.
run() {
  : > "$MOCK/menu-args"
  : > "$MOCK/menu-env"
  rm -f "$MOCK/answers"
  rm -f "$work/run"/*.lock
  bash "$installed/$1" "${@:2}" >/dev/null 2>&1
  args=$(cat "$MOCK/menu-args" 2>/dev/null)
}

# menu_anchor: the --anchor value the native menu was given (empty when none).
menu_anchor() {
  local -a a
  read -ra a <<< "$1"
  local i
  for (( i = 0; i < ${#a[@]}; i++ )); do
    if [[ ${a[i]} == --anchor ]]; then printf '%s' "${a[i+1]:-}"; return; fi
    if [[ ${a[i]} == --anchor=* ]]; then printf '%s' "${a[i]#--anchor=}"; return; fi
  done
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

# launcher.sh now uses native GTK3 app-launcher.py (covered in test-app-launcher.py).
run settings.sh
check "settings hub: without --anchor the native menu opens centred" \
  '[[ $args == *"--menu-id settings"* && $(menu_anchor "$args") == center ]]'
run power.sh
check "power menu: without --anchor (Super+Escape) the native menu opens centred" \
  '[[ $args == *"--menu-id power"* && $(menu_anchor "$args") == center ]]'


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

run settings.sh --anchor northwest
check "settings --anchor northwest: the native menu gets --anchor northwest" \
  '[[ $(menu_anchor "$args") == northwest ]]'
run power.sh --anchor northeast
check "power --anchor northeast: the native menu gets --anchor northeast" \
  '[[ $(menu_anchor "$args") == northeast ]]'
run power.sh --anchor=southeast
check "power --anchor=southeast: the --anchor=CORNER form works too" \
  '[[ $(menu_anchor "$args") == southeast ]]'
corner_aliases() {
  local pair a want
  for pair in north:north south:south east:east west:west top-left:top-left top-right:top-right bottom-left:bottom-left bottom-right:bottom-right; do
    a=${pair%%:*}; want=${pair#*:}
    run power.sh --anchor "$a"
    [[ $(menu_anchor "$args") == "$want" ]] || { echo "  power --anchor $a: $args"; return 1; }
  done
  run power.sh --corner top-right
  [[ $(menu_anchor "$args") == top-right ]] || { echo "  power --corner top-right: $args"; return 1; }
}
check "corners: every anchor and the --corner alias reach the native menu unchanged" corner_aliases
unknown_anchor_rejected() {
  python3 - "$hypr" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import demiarch_menu as m
try:
    m.normalize_anchor("bogus")
except ValueError:
    sys.exit(0)
sys.exit(1)
PY
}
run power.sh --anchor bogus
check "power: an unknown anchor is passed on, and the native menu refuses it instead of placing it" \
  '[[ $(menu_anchor "$args") == bogus ]] && unknown_anchor_rejected'
settings_list=$(bash "$installed/settings.sh" list 2>&1)
check "settings: list still works (the anchor parsing leaves other arguments alone)" \
  'grep -q "display-settings" <<< "$settings_list"'
run settings.sh --anchor northwest list
check "settings: list with --anchor does not open the menu" '[[ -z $args ]]'
centred_unchanged() {
  local s
  for s in settings.sh power.sh; do
    run "$s"
    [[ $(menu_anchor "$args") == center ]] || return 1
  done
}
check "centred: a keybind launch opens the native menu centred" centred_unchanged

# The native menu reads the bar height itself; a different bar height must not change the anchor.
sed -i 's/"height": 44/"height": 50/' "$desk/waybar/config.jsonc"
run power.sh --anchor southwest
bottom50=$args
run settings.sh --anchor northwest
check "true corner: a different bar height (50) keeps the anchors southwest and northwest" \
  '[[ $(menu_anchor "$bottom50") == southwest && $(menu_anchor "$args") == northwest ]]'
sed -i 's/"height": 50/"height": 44/' "$desk/waybar/config.jsonc"

# Click-outside backdrop (PR #40) still used, and still the fullscreen top layer.
backdrop_kept() {
  local s
  for s in settings.sh power.sh; do
    grep -q 'demiarch_menu.py' "$hypr/$s" || return 1
  done
  grep -q 'button-press-event", self._clicked' "$hypr/demiarch_menu.py" \
    && grep -q 'MENU_BACKDROP_NAMESPACE = "demiarch-menu-backdrop"' "$hypr/demiarch_menu.py" || return 1
  grep -q 'set_exclusive_zone(window, -1)' "$hypr/rofi-backdrop.py" \
    && ! grep -q -- '--anchor' "$hypr/rofi-backdrop.py" "$hypr/rofi-backdrop.sh" \
    && ! grep -q 'fullscreen' "$hypr/rofi-anchor.sh"
}
check "backdrop: the native menus draw their own click-outside backdrop (demiarch-menu-backdrop)" backdrop_kept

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

real_rofi=""
for d in $(tr ':' '\n' <<< "$system_path"); do
  [[ -n $d && $d != "$work/bin" && -x $d/rofi ]] && head -c 4 "$d/rofi" | grep -q ELF && { real_rofi=$d/rofi; break; }
done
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

# Update channel menu from a corner menu (demiArch #167).
unset DEMIARCH_ROFI_ANCHOR
chan_log() { grep -- "--menu-id channel" "$MOCK/menu-args" | tail -n 1; }
run channel.sh
check "channel: opened on its own, the menu stays centred"   '[[ $args == *"--menu-id channel"* && $(menu_anchor "$args") == center ]]'
run channel.sh --anchor northwest
check "channel --anchor northwest: the native menu gets --anchor northwest"   '[[ $(menu_anchor "$args") == northwest ]]'
run channel.sh --anchor southwest
check "channel --anchor southwest: the native menu gets --anchor southwest"   '[[ $(menu_anchor "$args") == southwest ]]'
DEMIARCH_ROFI_ANCHOR=southwest run channel.sh
check "channel: the app drawer's corner in DEMIARCH_ROFI_ANCHOR places the menu"   '[[ $(menu_anchor "$args") == southwest ]]'
DEMIARCH_ROFI_ANCHOR=southwest run channel.sh --anchor center
check "channel: an explicit --anchor wins over DEMIARCH_ROFI_ANCHOR"   '[[ $(menu_anchor "$args") == center ]]'
out=$(bash "$installed/channel.sh" --anchor northwest current 2>&1)
check "channel: current still works with --anchor" '[[ $out == main || $out == staging ]]'
err=$(bash "$installed/channel.sh" bogus 2>&1 >/dev/null); rc=$?
check "channel: an unknown option is still refused" '[[ $rc != 0 && $err == *"unknown option bogus"* ]]'

# The Settings Hub passes its corner to the Update channel menu.
hub_picks_channel() {  # settings.sh [ARGS]: open the hub, pick Update channel
  local row
  row=$(bash "$installed/settings.sh" list | awk -F'\t' '$1 == "update-channel" { print NR - 1; exit }')
  : > "$MOCK/menu-args"
  printf '%s\n' "$row" > "$MOCK/answers"
  bash "$installed/$1" "${@:2}" >/dev/null 2>&1
  args=$(chan_log)
}
hub_picks_channel settings.sh --anchor northwest
check "settings hub --anchor northwest: Update channel opens in the top-left corner"   '[[ $(menu_anchor "$args") == northwest ]]'
hub_picks_channel settings.sh
check "settings hub opened centred: Update channel stays centred"   '[[ $args == *"--menu-id channel"* && $(menu_anchor "$args") == center ]]'

# The app drawer (native GTK3 app-launcher.py) exports DEMIARCH_ROFI_ANCHOR for apps it launches.
: > "$MOCK/menu-args"; rm -f "$MOCK/answers"
DEMIARCH_ROFI_ANCHOR=southwest bash "$installed/settings.sh" launch update-channel >/dev/null 2>&1
args=$(chan_log)
check "app drawer --anchor southwest: Update channel from its desktop entry opens in the bottom-left corner"   '[[ $(menu_anchor "$args") == southwest ]]'
: > "$MOCK/menu-args"
DEMIARCH_ROFI_ANCHOR=center bash "$installed/settings.sh" launch update-channel >/dev/null 2>&1
args=$(chan_log)
check "app drawer opened centred: Update channel from its desktop entry stays centred"   '[[ $args == *"--menu-id channel"* && $(menu_anchor "$args") == center ]]'
# Backdrop handoff (demiArch #196) belonged to the rofi backdrop watcher. The native menus
# each draw and close their own backdrop, so switching menus writes no rofi handoff marker.
handoff=$work/run/demiarch-rofi-handoff.$(id -u)
rm -f "$handoff"; : > "$MOCK/menu-handoff"
hub_picks_channel settings.sh --anchor northwest
check "handoff: switching from the Settings Hub to Update channel writes no rofi handoff marker"   '[[ $(tr "\n" " " < "$MOCK/menu-handoff") == "no no " && ! -e $handoff ]]'
rm -f "$handoff"; : > "$MOCK/menu-handoff"
run channel.sh
check "handoff: opening the Update channel menu on its own leaves no marker"   '[[ $(tr "\n" " " < "$MOCK/menu-handoff") == "no " && ! -e $handoff ]]'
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
