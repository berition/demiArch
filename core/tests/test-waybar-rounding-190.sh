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
# Inner cards inside the pills (#275 review): renders a mock top bar and bottom bar with inner
# cards and checks the rendered pixels. On the sides facing into the screen, each pill keeps its
# 3px outer ring and 3px gradient border, with a 4px dark gap between the gradient and the inner
# card. The first and last cards sit 4px from the screen edge on the screen-edge sides, and those
# sides stay flush and borderless. The bars stay 44px tall. The bottom right pill starts with the
# mode card here, because the tray has no gradient card and paints no pixels of its own.
gtk_card_gaps_ok() {
  python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null || return 0
  command -v xvfb-run >/dev/null || return 0
  xvfb-run -a python3 - "$css" "$colors" <<'PY'
import os, shutil, sys, tempfile
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GdkPixbuf

css, colors = sys.argv[1], sys.argv[2]
problems = []



def module(name):
    widget = Gtk.EventBox()
    widget.get_style_context().add_class("widget")
    label = Gtk.Label(label="")
    label.set_name(name)
    widget.add(label)
    return widget

def workspace(active, empty, windows):
    button = Gtk.Button()
    button.set_relief(Gtk.ReliefStyle.NONE)
    if active:
        button.get_style_context().add_class("active")
    if empty:
        button.get_style_context().add_class("empty")
    box = Gtk.Box()
    label = Gtk.Label(label="")
    label.get_style_context().add_class("workspace-label")
    box.pack_start(label, False, False, 0)
    for _ in range(windows):
        window = Gtk.Label(label="")
        window.get_style_context().add_class("taskbar-window")
        box.pack_start(window, False, False, 0)
    button.add(box)
    return button

def render_cards(kind, groups, path):
    d = tempfile.mkdtemp()
    shutil.copy(css, os.path.join(d, "style.css"))
    shutil.copy(colors, os.path.join(d, "colors.css"))
    provider = Gtk.CssProvider()
    provider.load_from_path(os.path.join(d, "style.css"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    win = Gtk.OffscreenWindow()
    win.set_name("waybar")
    win.get_style_context().add_class(kind)
    row = Gtk.Box(spacing=0)
    win.add(row)
    for cls, mods in zip(("modules-left", "modules-center", "modules-right"), groups):
        box = Gtk.Box()
        box.get_style_context().add_class(cls)
        for m in mods:
            box.pack_start(m, False, False, 0)
        row.pack_start(box, False, False, 0)
        if cls == "modules-center":
            spacer = Gtk.Box()
            row.pack_start(spacer, True, True, 0)
    win.set_size_request(900, 44)
    win.show_all()
    for _ in range(8):
        while Gtk.events_pending():
            Gtk.main_iteration()
    win.get_pixbuf().savev(path, "png", [], [])
    Gtk.StyleContext.remove_provider_for_screen(Gdk.Screen.get_default(), provider)
    win.destroy()
    shutil.rmtree(d)

def workspaces():
    widget = Gtk.EventBox()
    widget.get_style_context().add_class("widget")
    box = Gtk.Box()
    box.set_name("workspaces")
    widget.add(box)
    # 1 inactive empty, 2 active empty, 3 inactive with two windows, 4 and 5 inactive empty.
    for i in range(5):
        box.pack_start(workspace(i == 1, i != 2, 2 if i == 2 else 0), False, False, 0)
    return widget

def pixels(path):
    pb = GdkPixbuf.Pixbuf.new_from_file(path)
    w, h, n, rs = pb.get_width(), pb.get_height(), pb.get_n_channels(), pb.get_rowstride()
    data = pb.get_pixels()
    return w, h, lambda x, y: tuple(data[y * rs + x * n:y * rs + x * n + 3])

def kind_of(p):
    if max(p) < 8:
        return "K"          # outer ring
    if min(p) > 140:
        return "C"          # light: inner card, or the active workspace gradient border
    if max(p) <= 60:
        return "."          # dark pill fill
    if min(p) >= 90:
        return "W"          # darkened window card
    return "B"              # inactive gradient border

def runs_of(seq):
    out = []
    for v in seq:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out

def show(seq):
    return " ".join(f"{c}{n}" for c, n in runs_of(seq))

work = tempfile.mkdtemp()
top = os.path.join(work, "top.png")
bottom = os.path.join(work, "bottom.png")
render_cards("demiarch-top", (
    [module("custom-settings"), module("custom-window-title")],
    [module("custom-date"), module("custom-clock")],
    [module("custom-power")]), top)
render_cards("demiarch-bottom", (
    [module("custom-start")],
    [workspaces()],
    [module("custom-mode"), module("pulseaudio"), module("custom-notifications")]),
    bottom)

def is_card(c):
    return c in ("C", "W")

# Horizontal: split the row into pills. A pill boundary is a ring run (K) that is followed by
# background/ring until the next pill, or the image edge. Simpler: pills are separated by runs
# of K. Walk runs and group.
def check_horizontal(name, px, y, w, ends):
    seq = [kind_of(px(x, y)) for x in range(w)]
    # Build pills: scan, a pill starts at x=0 or after a gap of K that is outside pills.
    # Use the known structure: split on K runs, but a pill's own side ring is K too.
    # Instead find card runs wider than 6 and look outward.
    runs = runs_of(seq)
    # positions
    pos = []
    x = 0
    for c, n in runs:
        pos.append((c, x, x + n))
        x += n
    cards = [i for i, (c, a, b) in enumerate(pos) if is_card(c) and b - a > 6]
    if not cards:
        problems.append(f"{name}: no inner cards on row {y}: {show(seq)}")
        return
    # group cards into pills: neighbouring cards separated by a 4px fill gap belong together
    groups = [[cards[0]]]
    for prev, cur in zip(cards, cards[1:]):
        between = pos[prev + 1:cur]
        if len(between) == 1 and between[0][0] == ".":
            groups[-1].append(cur)
        else:
            groups.append([cur])
    if len(groups) != len(ends):
        problems.append(f"{name}: expected {len(ends)} pills with cards, found {len(groups)}: {show(seq)}")
        return
    for group, (edge_left, edge_right) in zip(groups, ends):
        first, last = group[0], group[-1]
        # left of first card
        left = []
        i = first - 1
        while i >= 0 and pos[i][0] != "K":
            left.append(pos[i])
            i -= 1
        left.reverse()
        left_edge_of_image = i < 0
        if edge_left:
            if not left_edge_of_image or [(c, b - a) for c, a, b in left] != [(".", 4)]:
                problems.append(f"{name}: left screen-edge inset is not 4px dark fill: {show(seq)}")
        else:
            kinds = [c for c, a, b in left]
            lens = [b - a for c, a, b in left]
            # inward: [ring is before] border 3, fill 4. Active border is light (C) and 3px.
            if len(left) < 2 or left[-1][0] != "." or left[-1][2] - left[-1][1] != 4 or \
                    left[-2][0] not in ("B", "C") or left[-2][2] - left[-2][1] != 3:
                problems.append(f"{name}: left inward side is not 3px gradient, 4px dark gap: {show(seq)}")
            elif i < 0 or pos[i][2] - pos[i][1] < 3:
                problems.append(f"{name}: left inward side has no 3px outer ring: {show(seq)}")
        right = []
        i = last + 1
        while i < len(pos) and pos[i][0] != "K":
            right.append(pos[i])
            i += 1
        right_edge_of_image = i >= len(pos)
        if edge_right:
            if not right_edge_of_image or [(c, b - a) for c, a, b in right] != [(".", 4)]:
                problems.append(f"{name}: right screen-edge inset is not 4px dark fill: {show(seq)}")
        else:
            if len(right) < 2 or right[0][0] != "." or right[0][2] - right[0][1] != 4 or \
                    right[1][0] not in ("B", "C") or right[1][2] - right[1][1] != 3:
                problems.append(f"{name}: right inward side is not 4px dark gap, 3px gradient: {show(seq)}")
            elif i >= len(pos) or pos[i][2] - pos[i][1] < 3:
                problems.append(f"{name}: right inward side has no 3px outer ring: {show(seq)}")
        for a, b in zip(group, group[1:]):
            gap = pos[a + 1:b]
            if [(c, e - s) for c, s, e in gap] != [(".", 4)]:
                problems.append(f"{name}: gap between neighbouring cards is not 4px dark fill: {show(seq)}")

def check_vertical(name, px, x, h, screen_top):
    seq = [kind_of(px(x, y)) for y in range(h)]
    runs = runs_of(seq)
    pos = []
    y = 0
    for c, n in runs:
        pos.append((c, y, y + n))
        y += n
    cards = [i for i, (c, a, b) in enumerate(pos) if is_card(c) and b - a > 6]
    if len(cards) != 1:
        problems.append(f"{name}: expected one inner card in column {x}: {show(seq)}")
        return
    i = cards[0]
    above = pos[:i]
    below = pos[i + 1:]
    def lens(rs):
        return [(c, b - a) for c, a, b in rs]
    if screen_top:
        if lens(above) != [(".", 4)]:
            problems.append(f"{name}: top screen-edge inset is not 4px dark fill: {show(seq)}")
        b = lens(below)
        if len(b) != 3 or b[0] != (".", 4) or b[1][0] != "B" or b[1][1] != 3 or b[2][0] != "K" or b[2][1] != 3:
            problems.append(f"{name}: bottom inward side is not 4px dark gap, 3px gradient, 3px ring: {show(seq)}")
    else:
        a = lens(above)
        # optional headroom K before the ring (inactive workspace pills)
        rest = list(a)
        if rest and rest[0][0] == "K" and rest[0][1] > 3:
            # Inactive workspace pills start below the top of the bar (#88): headroom, then ring.
            rest[0] = ("K", 3)
        if len(rest) != 3 or rest[0][0] != "K" or rest[0][1] != 3 or rest[1][0] not in ("B", "C") or \
                rest[1][1] != 3 or rest[2] != (".", 4):
            problems.append(f"{name}: top inward side is not 3px ring, 3px gradient, 4px dark gap: {show(seq)}")
        if lens(below) != [(".", 4)]:
            problems.append(f"{name}: bottom screen-edge inset is not 4px dark fill: {show(seq)}")

tw, th, tpx = pixels(top)
bw, bh, bpx = pixels(bottom)
if th != 44 or bh != 44:
    problems.append(f"bars are not 44px tall: top {th}, bottom {bh}")

# Top: left pill touches the left screen edge, centre pill faces inward on both sides, right pill
# touches the right screen edge.
check_horizontal("top bar", tpx, 20, tw, [(True, False), (False, False), (False, True)])
# Bottom: left pill touches the left edge, five workspace pills face inward on both sides, right
# pill touches the right edge.
check_horizontal("bottom bar", bpx, 20, bw,
                 [(True, False)] + [(False, False)] * 5 + [(False, True)])

def card_columns(px, w, y):
    cols = []
    for x in range(w):
        if is_card(kind_of(px(x, y))):
            cols.append(x)
    groups = []
    for x in cols:
        if groups and x - groups[-1][-1] <= 1:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [g[len(g) // 2] for g in groups if len(g) > 6]

for x in card_columns(tpx, tw, 20)[:1] + card_columns(tpx, tw, 20)[-1:]:
    check_vertical("top bar card", tpx, x, th, True)
mids = card_columns(tpx, tw, 20)
if len(mids) >= 3:
    check_vertical("top centre card", tpx, mids[len(mids) // 2], th, True)

bcols = card_columns(bpx, bw, 20)
for x in bcols:
    check_vertical("bottom bar card", bpx, x, bh, False)

# Screen-edge sides stay flush and borderless: the left edge of the bottom left pill and the
# right edge of the bottom right pill are dark fill beside the cards, not ring or border.
if kind_of(bpx(0, 20)) != "." or kind_of(bpx(bw - 1, 20)) != ".":
    problems.append(f"screen edge sides are not flush: {bpx(0, 20)}, {bpx(bw - 1, 20)}")
if kind_of(tpx(0, 20)) != "." or kind_of(tpx(tw - 1, 20)) != ".":
    problems.append(f"top screen edge sides are not flush: {tpx(0, 20)}, {tpx(tw - 1, 20)}")
if problems:
  print("\n".join(problems), file=sys.stderr)
sys.exit(1 if problems else 0)
PY
}

check "GTK 3 renders inner cards with a 4px dark gap to the frame and 4px screen-edge insets (#275)" \
  gtk_card_gaps_ok

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
