#!/usr/bin/env bash
# Waybar look (#275): the pills match the Hyprland window look. Corners facing into the screen
# are 7px (rounding = 7), inactive workspace pills have 3px grouped corners where they face a
# neighbour, inner cards keep visible 4px concentric and 2px grouped corners, and corners against
# a screen edge stay 0. Each pill has a 3px outer ring in the borders-plus-plus default color
# and a 3px 45 degree gradient border: @on_primary to @on_tertiary on standard and inactive
# pills, @primary to @tertiary on the active workspace pill. #190 had used 2px, 1px and square
# corners and a plain 2px border.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
css=$repo/desktops/shared/waybar/style.css
colors=$repo/desktops/shared/waybar/colors.css
template=$repo/desktops/shared/matugen/templates/waybar.css
visuals=$repo/desktops/shared/hypr/visuals.lua
rules=$repo/desktops/shared/hypr/rules.lua

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

hyprland_look_ok() {
  grep -Eq '^[[:space:]]*rounding = 7,$' "$visuals" &&
    grep -Eq '^[[:space:]]*border_size = 3,$' "$visuals" &&
    grep -Eq 'active_border = \{ colors = \{ palette\.primary, palette\.tertiary \}, angle = 45 \}' "$visuals" &&
    grep -Eq 'inactive_border = \{ colors = \{ palette\.on_primary, palette\.on_tertiary \}, angle = 45 \}' "$visuals"
}

waybar_layer_rule_ok() {
  grep -q 'name = "bar-blur", match = { namespace = "\^waybar\$" }, blur = true' "$rules" &&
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
window#waybar|7px
window#waybar\.demiarch-top \.modules-left|0 0 7px 0
window#waybar\.demiarch-top \.modules-center|0 0 7px 7px
window#waybar\.demiarch-top \.modules-right|0 0 0 7px
window#waybar\.demiarch-bottom \.modules-left|0 7px 0 0
window#waybar\.demiarch-bottom \.modules-right|7px 0 0 0
#workspaces button:first-child:last-child|7px 7px 0 0
#workspaces > button.active|7px 7px 0 0
EOF
  [[ $(sed -n '/^#workspaces button:first-child {/,/^}/p' "$css" |
    sed -n 's/^  border-top-left-radius: \(.*\);$/\1/p') == 7px ]] || return 1
  [[ $(sed -n '/^#workspaces button:last-child {/,/^}/p' "$css" |
    sed -n 's/^  border-top-right-radius: \(.*\);$/\1/p') == 7px ]]
}

grouped_pills_ok() {
  [[ $(rule_radius '#workspaces button') == '3px 3px 0 0' ]]
}

# Every corner radius in the bar stylesheet is 0, 2px, 3px, 4px or 7px, and 7px is used. The
# tooltip and the tray context menus (#189) are separate popups, not bar pills.
corner_values_ok() {
  local bad
  bad=$(awk '
    /^tooltip \{$/ || /^menu,$/ { skip = 1 }
    skip && /^}/ { skip = 0; next }
    skip { next }
    /border(-[a-z]+)*-radius:/ {
      line = $0
      while (match(line, /[0-9.]+px/)) {
        value = substr(line, RSTART, RLENGTH - 2) + 0
        if (value != 2 && value != 3 && value != 4 && value != 7) print
        if (value == 7) seven = 1
        line = substr(line, RSTART + RLENGTH)
      }
    }
    END { if (!seven) print "no 7px corner" }
  ' "$css")
  [[ -z $bad ]]
}

# Inner cards: visible grouped corners (2px) and concentric ends (4px), as before #190.
inner_cards_ok() {
  local inner
  inner=$(awk '/^#workspaces \.workspace-label,$/ { on = 1 } on { print } on && /^}/ { exit }' "$css")
  grep -qx '  border-radius: 2px 2px 0 0;' <<< "$inner" || return 1
  [[ $(rule_radius '#custom-start') == '0 4px 0 0' ]] || return 1
  [[ $(awk '/^#custom-date,$/ && getline n && n == "#custom-clock {" { on = 1 } on { print } on && /^}/ { exit }' "$css" | sed -n 's/^  border-radius: \(.*\);$/\1/p') == '0 0 4px 4px' ]] ||
    return 1
  # The #282 corner rules: outer bottom ends 4px, grouped bottom corners facing each other 2px.
  grep -qx '  border-bottom-left-radius: 4px;' <<< "$(sed -n '/^window#waybar.demiarch-top .modules-center > widget > #custom-date {/,/^}/p' "$css")" || return 1
  grep -qx '  border-bottom-right-radius: 2px;' <<< "$(sed -n '/^window#waybar.demiarch-top .modules-center > widget > #custom-date {/,/^}/p' "$css")" || return 1
  grep -qx '  border-bottom-left-radius: 2px;' <<< "$(sed -n '/^window#waybar.demiarch-top .modules-center > widget > #custom-clock {/,/^}/p' "$css")" || return 1
  grep -qx '  border-bottom-right-radius: 4px;' <<< "$(sed -n '/^window#waybar.demiarch-top .modules-center > widget > #custom-clock {/,/^}/p' "$css")" || return 1
  [[ $(rule_radius '#custom-power') == '0 0 0 4px' ]] || return 1
  grep -qx '  border-top-left-radius: 4px;' <<< "$(awk '
    /^#workspaces button:first-child \.workspace-label,$/ { on = 1 } on { print } on && /^}/ { exit }' "$css")" ||
    return 1
  grep -qx '  border-bottom-right-radius: 4px;' <<< "$(awk '
    /^window#waybar\.demiarch-top \.modules-left > widget:last-child > #custom-settings,$/ { on = 1 }
    on { print } on && /^}/ { exit }' "$css")" || return 1
  grep -qx '  border-top-left-radius: 4px;' <<< "$(awk '
    /^window#waybar\.demiarch-bottom \.modules-right > widget:first-child > #tray,$/ { on = 1 }
    on { print } on && /^}/ { exit }' "$css")"
}

pill_group() {
  awk '/^window#waybar\.demiarch-top \.modules-left,$/ { on = 1 } on { print } on && /^}/ { exit }' "$css"
}

frame_ok() {
  local group ws active
  group=$(pill_group)
  grep -qx '  border: 3px solid transparent;' <<< "$group" || return 1
  grep -qx '  padding: 3px;' <<< "$group" || return 1
  grep -qx '    linear-gradient(45deg, @on_primary, @on_tertiary),' <<< "$group" || return 1
  grep -qx '    linear-gradient(rgba(0, 0, 0, 0.933), rgba(0, 0, 0, 0.933));' <<< "$group" || return 1
  grep -qx '  background-clip: content-box, padding-box, border-box;' <<< "$group" || return 1
  ws=$(sed -n '/^#workspaces button {/,/^}/p' "$css")
  grep -qx '  border: 3px solid transparent;' <<< "$ws" || return 1
  grep -qx '  border-bottom: none;' <<< "$ws" || return 1
  grep -qx '    linear-gradient(45deg, @on_primary, @on_tertiary),' <<< "$ws" || return 1
  grep -qx '    linear-gradient(rgba(0, 0, 0, 0.933), rgba(0, 0, 0, 0.933));' <<< "$ws" || return 1
  active=$(sed -n '/^#workspaces > button.active {/,/^}/p' "$css")
  grep -qx '    linear-gradient(45deg, @primary, @tertiary),' <<< "$active" || return 1
  # No plain 2px pill border is left.
  ! grep -q 'border: 2px solid' <<< "$group$ws"
}

colors_ok() {
  grep -qx '@define-color on_primary #292a60;' "$colors" &&
    grep -qx '@define-color on_tertiary #46263a;' "$colors" &&
    grep -qx '@define-color on_primary {{colors.on_primary.default.hex}};' "$template" &&
    grep -qx '@define-color on_tertiary {{colors.on_tertiary.default.hex}};' "$template" &&
    # Fallbacks before the import, for colors.css files written before these colors existed.
    [[ $(grep -n '^@define-color on_primary #292a60;$' "$css" | cut -d: -f1) -lt \
       $(grep -n '^@import "colors.css";$' "$css" | cut -d: -f1) ]] &&
    [[ $(grep -n '^@define-color on_tertiary #46263a;$' "$css" | cut -d: -f1) -lt \
       $(grep -n '^@import "colors.css";$' "$css" | cut -d: -f1) ]]
}

# GTK 3 parse and render check. Renders a mock bottom bar (left pill, three workspace pills with
# the middle one active, right pill) with the default colors, with a colors.css from before
# #275 (no on_primary / on_tertiary), and with a colors.css that defines different ones.
gtk_render_ok() {
  python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null || return 0
  command -v xvfb-run >/dev/null || return 0
  xvfb-run -a python3 - "$css" "$colors" <<'PY'
import os, shutil, sys, tempfile
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GdkPixbuf

css, colors = sys.argv[1], sys.argv[2]
base = open(colors, encoding="utf-8").read()
old = base.replace("@define-color on_primary #292a60;\n", "").replace(
    "@define-color on_tertiary #46263a;\n", "")
custom = base.replace("@define-color on_primary #292a60;", "@define-color on_primary #ff0000;").replace(
    "@define-color on_tertiary #46263a;", "@define-color on_tertiary #ff0000;")
assert old != base and custom != base

def render(colors_text, path):
    d = tempfile.mkdtemp()
    shutil.copy(css, os.path.join(d, "style.css"))
    with open(os.path.join(d, "colors.css"), "w", encoding="utf-8") as fh:
        fh.write(colors_text)
    errors = []
    provider = Gtk.CssProvider()
    provider.connect("parsing-error", lambda _p, _s, err: errors.append(err.message))
    provider.load_from_path(os.path.join(d, "style.css"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    win = Gtk.OffscreenWindow()
    win.set_name("waybar")
    win.get_style_context().add_class("demiarch-bottom")
    row = Gtk.Box(spacing=0)
    win.add(row)
    def pill(cls):
        box = Gtk.Box()
        box.get_style_context().add_class(cls)
        box.set_size_request(90, 44)
        row.pack_start(box, False, False, 0)
    pill("modules-left")
    ws = Gtk.Box()
    ws.set_name("workspaces")
    row.pack_start(ws, False, False, 0)
    for i in range(3):
        button = Gtk.Button()
        button.set_size_request(70, -1)
        ws.pack_start(button, False, False, 0)
        if i == 1:
            button.get_style_context().add_class("active")
    pill("modules-right")
    win.show_all()
    for _ in range(5):
        while Gtk.events_pending():
            Gtk.main_iteration()
    win.get_pixbuf().savev(path, "png", [], [])
    Gtk.StyleContext.remove_provider_for_screen(Gdk.Screen.get_default(), provider)
    win.destroy()
    shutil.rmtree(d)
    return errors

def pixels(path):
    pb = GdkPixbuf.Pixbuf.new_from_file(path)
    w, h, n, rs = pb.get_width(), pb.get_height(), pb.get_n_channels(), pb.get_rowstride()
    data = pb.get_pixels()
    return w, h, lambda x, y: tuple(data[y * rs + x * n:y * rs + x * n + 3])

def near(a, b, tol=6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))

work = tempfile.mkdtemp()
problems = []
shots = {}
for name, text in (("default", base), ("old", old), ("custom", custom)):
    path = os.path.join(work, name + ".png")
    errs = render(text, path)
    if errs:
        problems.append(f"{name}: GTK 3 CSS errors: {errs}")
    shots[name] = pixels(path)

w, h, px = shots["default"]
# Bottom left pill, middle column: ring, gradient border, fill from the top; fill to the bottom edge.
x = 45
col = [px(x, y) for y in range(h)]
if not all(near(c, (0, 0, 0), 12) for c in col[0:3]):
    problems.append(f"left pill: no 3px outer ring on top: {col[0:3]}")
if not all(near(c, (60, 39, 71), 8) for c in col[3:6]):
    problems.append(f"left pill: no 3px @on_primary gradient border: {col[3:6]}")
if not near(col[8], (23, 21, 30), 6) or not near(col[h - 1], (22, 21, 31), 6):
    problems.append(f"left pill: fill or bottom screen edge wrong: {col[8]}, {col[h - 1]}")
# Screen edge sides stay flush: the left edge of the left pill and the right edge of the right
# pill are fill, not ring or border.
if not near(px(0, 22), (21, 21, 32), 6) or not near(px(w - 1, 22), (23, 21, 29), 6):
    problems.append(f"screen edge sides are not flush: {px(0, 22)}, {px(w - 1, 22)}")
# Active workspace pill: @primary to @tertiary gradient border under the ring.
acol = [px(195, y) for y in range(h)]
if not all(near(c, (0, 0, 0), 12) for c in acol[0:3]):
    problems.append(f"active pill: no 3px outer ring on top: {acol[0:3]}")
if not all(c[0] > 180 and c[2] > 180 for c in acol[4:6]):
    problems.append(f"active pill: border is not the @primary to @tertiary gradient: {acol[3:6]}")
# Old colors.css: the fallbacks give the same inactive gradient as the default palette.
_, _, oldpx = shots["old"]
if [oldpx(x, y) for y in range(h)] != col:
    problems.append("old colors.css without on_primary/on_tertiary does not fall back to the defaults")
# A colors.css that defines them wins over the fallbacks.
_, _, cpx = shots["custom"]
if not all(near(cpx(x, y), (255, 0, 0), 4) for y in (3, 4, 5)):
    problems.append(f"colors.css does not override the fallback colors: {[cpx(x, y) for y in (3, 4, 5)]}")
shutil.rmtree(work)
if problems:
    print("\n".join(problems), file=sys.stderr)
sys.exit(1 if problems else 0)
PY
}

check "Hyprland windows use rounding = 7, border_size = 3 and 45 degree gradient borders" hyprland_look_ok
check "the Waybar layer rule blurs the bar and sets no rounding" waybar_layer_rule_ok
check "pill corners facing into the screen use the 7px radius (#275)" outer_pills_ok
check "grouped workspace pills use 3px where they face a neighbour (#275)" grouped_pills_ok
check "bar corners are 0, 2px, 3px, 4px or 7px, and 7px is used (#275)" corner_values_ok
check "inner cards keep visible 4px concentric and 2px grouped corners (#275)" inner_cards_ok
check "pills have a 3px outer ring and a 3px 45 degree gradient border (#275)" frame_ok
check "on_primary and on_tertiary are exported, with fallbacks before the import (#275)" colors_ok
check "GTK 3 parses and renders the pill frame, screen edges and color fallbacks (#275)" gtk_render_ok

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
