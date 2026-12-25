#!/usr/bin/env bash
# Tests for dark GTK context menus and file pickers (demiArch #189):
#   - Waybar's style.css styles tray context menus (menu, menuitem, hover, disabled,
#     separator) with the bar's matugen colors (@container, @text, @muted, @primary);
#   - matugen renders templates/gtk-3.css and templates/gtk.css with rules for menus,
#     menuitems, popovers, dialogs and file choosers in dark matugen colors, GTK3 loads the
#     GTK3 file and GTK4 the GTK4 file with zero parsing errors (under xvfb-run when there is
#     no display), and a GTK4 FileChooserDialog with the light theme draws no light
#     (#f6f5f4) pixels any more;
#   - desktop_gtk_dark_settings writes gtk-theme-name=Adwaita-dark and
#     gtk-application-prefer-dark-theme=1 to a fresh GTK3 settings.ini and
#     gtk-application-prefer-dark-theme=1 to a fresh GTK4 settings.ini, keeps keys that are
#     already there (an icon theme, a gtk-theme-name picked by hand), edits a linked
#     settings.ini through its link, writes nothing on a dry run, changes nothing on a second
#     run, and runs from desktop_colors_setup.
# Offline.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# ─────────────────────────────────────────────────────────────────── Waybar tray menus ──
waybar_css=$shared/waybar/style.css

# block SELECTOR_REGEX: the declarations of the first rule whose selector list matches.
block() {
  awk -v sel="$1" '
    !f && $0 ~ sel { f = 1 }
    f { print }
    f && /^\}/ { exit }' "$waybar_css"
}

waybar_menu_rules() {
  local b
  grep -q '^@import "colors.css";' "$waybar_css" || return 1
  b=$(block '^menu,$')
  [[ $b == *'background-color: @container;'* && $b == *'color: @text;'* ]] || return 1
  [[ $b == *'.menu,'* || $(block '^menu,$') == *menu* ]] || return 1
  grep -qx '.context-menu {' "$waybar_css" || return 1
  b=$(block '^menu menuitem,$')
  [[ $b == *'color: @text;'* ]] || return 1
  b=$(block '^menu menuitem:hover,$')
  [[ $b == *'@primary'* && $b == *'color: @text;'* && $b == *'menuitem:selected'* ]] || return 1
  b=$(block '^menu menuitem:disabled,$')
  [[ $b == *'color: @muted;'* ]] || return 1
  b=$(block '^menu separator,$')
  [[ $b == *'background-color: alpha(@text'* ]] || return 1
}
check "Waybar style.css: tray menu, menuitem, hover, disabled and separator use the matugen colors (#189)" \
  waybar_menu_rules

# ─────────────────────────────────────────────────────────────── matugen GTK templates ──
matugen_bin=''
if command -v matugen > /dev/null; then matugen_bin=$(command -v matugen); fi

render() {
  local tpl=$1 out=$2 cfg
  if [[ -n $matugen_bin ]]; then
    cfg=$work/matugen-$RANDOM.toml
    printf '[config]\n\n[templates.t]\ninput_path = "%s"\noutput_path = "%s"\n' "$tpl" "$out" > "$cfg"
    HOME=$work/home XDG_CONFIG_HOME=$work/home/.config \
      "$matugen_bin" -q -c "$cfg" image "$shared/wallpapers/demiarch-default.jpg" --source-color-index 0 > /dev/null 2>&1 || return 1
    [[ -s $out ]] && ! grep -q '{{' "$out"
  else
    sed -E 's/\{\{colors\.[a-z_]+\.default\.hex\}\}/#336699/g' "$tpl" > "$out"
    ! grep -q '{{' "$out"
  fi
}

gtk_parse_errors() {
  local runner=()
  if [[ -z ${DISPLAY:-} ]] && command -v xvfb-run > /dev/null; then runner=(xvfb-run -a); fi
  "${runner[@]}" python3 - "$1" "$2" <<'PY' 2> "$work/stderr"
import sys
import gi
gi.require_version("Gtk", sys.argv[1])
from gi.repository import Gtk
errors = []
provider = Gtk.CssProvider()
provider.connect("parsing-error", lambda _p, section, err: errors.append(f"{section}: {err}"))
try:
    provider.load_from_path(sys.argv[2])
except Exception as exc:
    errors.append(f"exception: {exc}")
for e in errors:
    print(e, file=sys.stderr)
print(len(errors))
PY
}

gtk_available() {
  python3 -c "import gi; gi.require_version('Gtk', '$1')" 2> /dev/null
}

rendered_by_matugen() { [[ -n $matugen_bin ]]; }
if rendered_by_matugen; then
  echo "matugen: $("$matugen_bin" --version 2> /dev/null)"
else
  echo "note: matugen is not installed here; templates are rendered with sample colors"
fi

render "$shared/matugen/templates/gtk-3.css" "$work/gtk3.css" || echo "render of gtk-3.css failed"
render "$shared/matugen/templates/gtk.css" "$work/gtk4.css" || echo "render of gtk.css failed"

# dark_hex FILE COLOR_NAME: the named color is a dark #rrggbb (relative luminance well below mid).
dark_hex() {
  local hex
  hex=$(sed -n "s/^@define-color $2 \(#[0-9a-fA-F]\{6\}\);$/\1/p" "$1" | head -1)
  [[ -n $hex ]] || return 1
  python3 - "$hex" <<'PY'
import sys
h = sys.argv[1].lstrip("#")
r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
sys.exit(0 if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.2 else 1)
PY
}

# light_hex FILE COLOR_NAME: the named color is light text.
light_hex() {
  local hex
  hex=$(sed -n "s/^@define-color $2 \(#[0-9a-fA-F]\{6\}\);$/\1/p" "$1" | head -1)
  [[ -n $hex ]] || return 1
  python3 - "$hex" <<'PY'
import sys
h = sys.argv[1].lstrip("#")
r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
sys.exit(0 if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.6 else 1)
PY
}

# targets_menus_and_pickers FILE: rules for menus, menuitems (hover, disabled), separators,
# popovers, dialogs and file choosers, painted with the popover/dialog/view named colors.
targets_menus_and_pickers() {
  local f=$1
  [[ -s $f ]] || return 1
  ! grep -q '{{' "$f" || return 1
  grep -qx 'menu,' "$f" && grep -qx 'menuitem {' "$f" || return 1
  grep -q '^menuitem:hover,$' "$f" && grep -q '^menuitem:disabled {$\|^menuitem:disabled,$' "$f" || return 1
  grep -q '^menu separator,$' "$f" || return 1
  grep -qx 'popover,' "$f" && grep -q '^popover > contents {' "$f" || return 1
  grep -q 'dialog' "$f" || return 1
  grep -qx 'filechooser,' "$f" && grep -q '^placessidebar,$' "$f" || return 1
  grep -q 'background-color: @popover_bg_color;' "$f" || return 1
  grep -q 'background-color: @view_bg_color;' "$f" || return 1
  grep -q 'background-color: @dialog_bg_color;' "$f" || return 1
  dark_hex "$f" popover_bg_color && dark_hex "$f" dialog_bg_color && dark_hex "$f" view_bg_color &&
    dark_hex "$f" window_bg_color && light_hex "$f" popover_fg_color
}
check "matugen: rendered gtk-3.css targets menus, popovers, dialogs and file choosers with dark colors" \
  targets_menus_and_pickers "$work/gtk3.css"
check "matugen: rendered gtk.css targets menus, popovers, dialogs and file choosers with dark colors" \
  targets_menus_and_pickers "$work/gtk4.css"

gtk4_dialog_buttons_styled() {
  grep -q '^window.dialog button,$' "$work/gtk4.css" &&
    grep -q '^filechooser box.view {$' "$work/gtk4.css" &&
    grep -q '^filechooser paned > separator {$' "$work/gtk4.css"
}
check "gtk.css: GTK4 dialog buttons, the path bar line and the places divider are styled (#189)" \
  gtk4_dialog_buttons_styled

if gtk_available 3.0; then
  gtk3_parses_clean() {
    local n
    n=$(gtk_parse_errors 3.0 "$work/gtk3.css")
    [[ $n == 0 ]] || { echo "  GTK3 parsing errors: $n"; cat "$work/stderr"; return 1; }
  }
  check "GTK3 loads the rendered gtk-3.0/gtk.css with zero parsing errors" gtk3_parses_clean
else
  echo "skip GTK3 parse check: GTK3 PyGObject is not installed here"
fi

if gtk_available 4.0; then
  gtk4_parses_clean() {
    local n
    n=$(gtk_parse_errors 4.0 "$work/gtk4.css")
    [[ $n == 0 ]] || { echo "  GTK4 parsing errors: $n"; cat "$work/stderr"; return 1; }
  }
  check "GTK4 loads the rendered gtk-4.0/gtk.css with zero parsing errors" gtk4_parses_clean
else
  echo "skip GTK4 parse check: GTK4 PyGObject is not installed here"
fi

# A GTK4 FileChooserDialog under the light theme, drawn to a PNG: count pixels of the light
# theme's file chooser background (#f6f5f4). Without the new rules there are hundreds.
if gtk_available 4.0 && python3 -c 'import gi; gi.require_version("Gsk", "4.0")' 2> /dev/null \
  && python3 -c 'import PIL' 2> /dev/null; then
  cat > "$work/chooser4.py" <<'PY'
import sys, gi
gi.require_version("Gtk", "4.0"); gi.require_version("Gsk", "4.0")
from gi.repository import Gtk, Gdk, GLib, Gsk
Gtk.init()
Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", False)
if sys.argv[2] != "-":
    p = Gtk.CssProvider()
    p.load_from_path(sys.argv[2])
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_USER)
d = Gtk.FileChooserDialog(title="Open", action=Gtk.FileChooserAction.OPEN)
d.add_button("Cancel", 0); d.add_button("Open", 1)
d.set_default_size(800, 500)
d.present()
loop = GLib.MainLoop()
GLib.timeout_add(900, lambda: (loop.quit(), False)[1])
loop.run()
snap = Gtk.Snapshot.new()
Gtk.WidgetPaintable.new(d).snapshot(snap, d.get_width(), d.get_height())
rend = Gsk.CairoRenderer.new(); rend.realize(None)
rend.render_texture(snap.to_node(), None).save_to_png(sys.argv[1])
import os
os._exit(0)  # GTK sometimes aborts while tearing down the chooser
PY
  light_pixels() {
    python3 - "$1" <<'PY'
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert("RGB")
print(sum(1 for p in im.getdata() if p == (246, 245, 244)))
PY
  }
  chooser_shot() {
    local runner=()
    if [[ -z ${DISPLAY:-} ]] && command -v xvfb-run > /dev/null; then runner=(xvfb-run -a); fi
    "${runner[@]}" python3 "$work/chooser4.py" "$1" "$2" > /dev/null 2>&1
    [[ -s $1 ]]
  }
  gtk4_chooser_not_light() {
    local before after
    chooser_shot "$work/before.png" - && chooser_shot "$work/after.png" "$work/gtk4.css" || return 1
    before=$(light_pixels "$work/before.png")
    after=$(light_pixels "$work/after.png")
    echo "  light #f6f5f4 pixels: $before without the rules, $after with them"
    [[ ${before:-0} -gt 100 && ${after:-1} == 0 ]]
  }
  check "GTK4 file chooser (light theme): the rendered gtk.css leaves no #f6f5f4 pixels" gtk4_chooser_not_light
else
  echo "skip GTK4 file chooser screenshot check: GTK4 PyGObject, Gsk or Pillow is not installed here"
fi

# ───────────────────────────────────────────────────────────── desktop_gtk_dark_settings ──
H=$work/settings-home

# run_dark [VAR=VALUE...]: desktop_gtk_dark_settings for the temporary home.
run_dark() {
  # shellcheck disable=SC2016  # the inner script expands these when it runs
  env HOME="$H" USER="$(id -un)" DEMIARCH_ROOT="$repo" "$@" bash -c '
    source "$DEMIARCH_ROOT/lib/common.sh"
    source "$DEMIARCH_ROOT/lib/packages.sh"
    desktop_gtk_dark_settings "$1"' _ "$H" > "$work/out" 2>&1
}

# run_colors: desktop_colors_setup, which calls desktop_gtk_dark_settings.
run_colors() {
  # shellcheck disable=SC2016  # the inner script expands these when it runs
  env HOME="$H" USER="$(id -un)" DEMIARCH_ROOT="$repo" bash -c '
    source "$DEMIARCH_ROOT/lib/common.sh"
    source "$DEMIARCH_ROOT/lib/packages.sh"
    desktop_colors_setup' > "$work/out" 2>&1
}

gtk3() { printf '%s' "$H/.config/gtk-3.0/settings.ini"; }
gtk4() { printf '%s' "$H/.config/gtk-4.0/settings.ini"; }
fresh() { rm -rf "$H"; mkdir -p "$H"; }

fresh_files() {
  fresh
  run_dark || return 1
  grep -qx '\[Settings\]' "$(gtk3)" && grep -qx 'gtk-theme-name=Adwaita-dark' "$(gtk3)" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk3)" &&
    grep -qx '\[Settings\]' "$(gtk4)" && grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk4)" &&
    ! grep -q 'gtk-theme-name' "$(gtk4)"
}
check "fresh: GTK3 settings.ini gets Adwaita-dark and prefer-dark, GTK4 gets prefer-dark" fresh_files

existing_keys_kept() {
  fresh
  mkdir -p "$H/.config/gtk-3.0" "$H/.config/gtk-4.0"
  printf '[Settings]\ngtk-icon-theme-name=Papirus-Dark\ngtk-theme-name=MyTheme\n' > "$(gtk3)"
  printf '[Settings]\ngtk-icon-theme-name=Papirus-Dark\ngtk-application-prefer-dark-theme=0\n' > "$(gtk4)"
  run_dark || return 1
  grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$(gtk3)" && grep -qx 'gtk-theme-name=MyTheme' "$(gtk3)" &&
    ! grep -q 'gtk-theme-name=Adwaita-dark' "$(gtk3)" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk3)" &&
    grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$(gtk4)" &&
    grep -qx 'gtk-application-prefer-dark-theme=0' "$(gtk4)" &&
    [[ $(grep -c 'prefer-dark-theme' "$(gtk4)") == 1 ]]
}
check "existing: icon theme and a hand-picked gtk-theme-name or dark preference stay" existing_keys_kept

existing_without_settings_section() {
  fresh
  mkdir -p "$H/.config/gtk-3.0"
  printf '# my gtk3 settings\n' > "$(gtk3)"
  run_dark || return 1
  grep -qx '\[Settings\]' "$(gtk3)" && grep -qx 'gtk-theme-name=Adwaita-dark' "$(gtk3)" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk3)" && grep -qx '# my gtk3 settings' "$(gtk3)"
}
check "existing: a file without [Settings] gets the section and keeps its content" \
  existing_without_settings_section

linked_file_edited_in_place() {
  fresh
  mkdir -p "$H/.config/gtk-3.0" "$H/.config/gtk-4.0" "$H/dotfiles"
  printf '[Settings]\ngtk-icon-theme-name=Papirus-Dark\n' > "$H/dotfiles/gtk3.ini"
  printf '[Settings]\ngtk-icon-theme-name=Papirus-Dark\n' > "$H/dotfiles/gtk4.ini"
  ln -s "$H/dotfiles/gtk3.ini" "$(gtk3)"
  ln -s "$H/dotfiles/gtk4.ini" "$(gtk4)"
  run_dark || return 1
  [[ -L $(gtk3) && -L $(gtk4) ]] || return 1
  grep -qx 'gtk-theme-name=Adwaita-dark' "$H/dotfiles/gtk3.ini" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$H/dotfiles/gtk3.ini" &&
    grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$H/dotfiles/gtk3.ini" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$H/dotfiles/gtk4.ini"
}
check "linked: a symlinked settings.ini stays a link and its target gains the keys" linked_file_edited_in_place

dry_run_writes_nothing() {
  fresh
  run_dark DEMIARCH_DRY_RUN=1 || return 1
  [[ ! -e $(gtk3) && ! -e $(gtk4) ]] || return 1
  grep -q 'would write' "$work/out" || return 1
  mkdir -p "$H/.config/gtk-3.0" "$H/.config/gtk-4.0"
  printf '[Settings]\ngtk-icon-theme-name=Papirus-Dark\n' > "$(gtk3)"
  cp "$(gtk3)" "$(gtk4)"
  cp "$(gtk3)" "$work/gtk3.before"
  run_dark DEMIARCH_DRY_RUN=1 || return 1
  cmp -s "$(gtk3)" "$work/gtk3.before" && cmp -s "$(gtk4)" "$work/gtk3.before" &&
    grep -q 'would add' "$work/out"
}
check "dry run: says what it would do and writes nothing" dry_run_writes_nothing

second_run_changes_nothing() {
  fresh
  run_dark || return 1
  cp "$(gtk3)" "$work/gtk3.first"
  cp "$(gtk4)" "$work/gtk4.first"
  run_dark || return 1
  cmp -s "$(gtk3)" "$work/gtk3.first" && cmp -s "$(gtk4)" "$work/gtk4.first" &&
    [[ $(grep -c '^gtk-theme-name=' "$(gtk3)") == 1 ]] &&
    [[ $(grep -c '^gtk-application-prefer-dark-theme=' "$(gtk3)") == 1 ]] &&
    [[ $(grep -c '^\[Settings\]' "$(gtk3)") == 1 ]]
}
check "idempotent: a second run leaves both files unchanged" second_run_changes_nothing

colors_setup_runs_it() {
  fresh
  run_colors || { cat "$work/out"; return 1; }
  grep -qx 'gtk-theme-name=Adwaita-dark' "$(gtk3)" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk4)"
}
check "desktop_colors_setup writes the dark GTK settings" colors_setup_runs_it

echo
echo "$passed passed, $failed failed"
[[ $failed == 0 ]]
