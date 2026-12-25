#!/usr/bin/env bash
# GTK colors from matugen (demiArch #210). GTK3 apps read ~/.config/gtk-3.0/gtk.css and warned
# about CSS Color 4 syntax (rgb(0 0 0 / 80%)) and the :root block of CSS variables that only
# libadwaita/GTK4 reads. Checks that:
#   - matugen writes GTK3 from templates/gtk-3.css and GTK4 from templates/gtk.css, and the
#     GTK3 template is linked like the others;
#   - the rendered GTK3 gtk.css loads in GTK3 with zero parsing errors (Gtk.CssProvider,
#     parsing-error signal and stderr), under xvfb-run when there is no display;
#   - the rendered GTK4 gtk.css keeps its named colors and :root variables, and loads in GTK4
#     with zero parsing errors when GTK4 is available;
#   - an existing install whose ~/.config/gtk-3.0/gtk.css still has the old shared content gets
#     it rewritten from gtk-3.css by the next matugen run (demiarch rebuild, which demiarch
#     update runs, re-themes the current wallpaper), when matugen is installed.
# Templates are rendered by matugen when it is installed, otherwise by filling in the
# {{colors.*.default.hex}} placeholders with sample colors. Offline.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
shared=$repo/desktops/shared/matugen
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# render TEMPLATE OUT: the file matugen would write from TEMPLATE.
matugen_bin=''
if command -v matugen > /dev/null; then matugen_bin=$(command -v matugen); fi

render() {
  local tpl=$1 out=$2 cfg
  if [[ -n $matugen_bin ]]; then
    cfg=$work/matugen-$RANDOM.toml
    printf '[config]\n\n[templates.t]\ninput_path = "%s"\noutput_path = "%s"\n' "$tpl" "$out" > "$cfg"
    HOME=$work/home XDG_CONFIG_HOME=$work/home/.config \
      "$matugen_bin" -q -c "$cfg" image "$repo/desktops/shared/wallpapers/demiarch-default.jpg" --source-color-index 0 > /dev/null 2>&1 || return 1
    [[ -s $out ]] && ! grep -q '{{' "$out"
  else
    sed -E 's/\{\{colors\.[a-z_]+\.default\.hex\}\}/#336699/g' "$tpl" > "$out"
    ! grep -q '{{' "$out"
  fi
}

# parse VERSION FILE: prints the number of GTK parsing errors (signal + stderr + exception).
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
except Exception as exc:  # GTK3 raises on the first error as well
    errors.append(f"exception: {exc}")
for e in errors:
    print(e, file=sys.stderr)
print(len(errors))
PY
}

gtk_available() {
  python3 -c "import gi; gi.require_version('Gtk', '$1')" 2> /dev/null
}

config_outputs_split() {
  local cfg=$shared/config.toml
  [[ $(sed -n '/^\[templates.gtk3\]/,/^\[/s|^input_path = ||p' "$cfg") == "'./templates/gtk-3.css'" ]] || return 1
  grep -q "^output_path = '~/.config/gtk-3.0/gtk.css'" "$cfg" || return 1
  [[ $(sed -n '/^\[templates.gtk4\]/,/^\[/s|^input_path = ||p' "$cfg") == "'./templates/gtk.css'" ]] || return 1
  [[ -f $shared/templates/gtk-3.css ]] || return 1
  grep -q 'desktops/shared/matugen/templates/gtk-3.css:~/.config/matugen/templates/gtk-3.css' "$repo/packages/matugen.conf"
}
check "matugen: GTK3 gtk.css comes from gtk-3.css, GTK4 gtk.css from gtk.css, and gtk-3.css is linked (#210)" \
  config_outputs_split

gtk3_template_clean() {
  local t=$shared/templates/gtk-3.css
  ! grep -v '^[[:space:]]*/\*\|^[[:space:]]' "$t" | grep -Eq ':root|--[a-z-]+-color:' || return 1
  ! grep -Eq 'rgba?\([^)]*[0-9] [0-9]|/ *[0-9.]+%?\)' "$t" || return 1
  grep -q '^@define-color warning_fg_color rgba(0, 0, 0, 0.8);$' "$t" &&
    grep -q '^@define-color accent_bg_color ' "$t"
}
check "gtk-3.css: no :root block or CSS variables, no CSS Color 4 syntax, warning_fg_color is rgba(0, 0, 0, 0.8)" \
  gtk3_template_clean

render "$shared/templates/gtk-3.css" "$work/gtk3.css" || echo "render of gtk-3.css failed"
render "$shared/templates/gtk.css" "$work/gtk4.css" || echo "render of gtk.css failed"

gtk3_parses_clean() {
  local n
  gtk_available 3.0 || { echo "  SKIP  no GTK3 PyGObject"; return 1; }
  n=$(gtk_parse_errors 3.0 "$work/gtk3.css")
  [[ $n == 0 ]] || { echo "  GTK3 parsing errors: $n"; cat "$work/stderr"; return 1; }
  ! grep -q 'Theme parsing error\|Gtk-WARNING.*css' "$work/stderr"
}
check "GTK3 loads the rendered gtk-3.0/gtk.css with zero parsing warnings (#210)" gtk3_parses_clean

# The old shared file is what GTK3 used to get: it must be the thing that warns, so the check
# above is known to catch the bug.
gtk3_detects_old_warnings() {
  local n old=$work/old.css
  gtk_available 3.0 || return 1
  { cat "$work/gtk3.css"; printf '\n:root {\n  --warning-fg-color: rgb(0 0 0 / 80%%);\n}\n'; } > "$old"
  sed -i 's/rgba(0, 0, 0, 0.8)/rgb(0 0 0 \/ 80%)/' "$old"
  n=$(gtk_parse_errors 3.0 "$old")
  [[ ${n:-0} -gt 0 ]]
}
check "GTK3 reports parsing errors for the old CSS Color 4 / :root content (the check can fail)" \
  gtk3_detects_old_warnings

gtk4_template_kept() {
  local t=$work/gtk4.css
  [[ -s $t ]] && grep -q '^:root {' "$t" && grep -q '^  --accent-bg-color: ' "$t" &&
    grep -q '^@define-color accent_bg_color ' "$t" &&
    diff <(grep '^@define-color' "$t") <(grep '^@define-color' "$work/gtk3.css" | sed 's/rgba(0, 0, 0, 0.8)/rgb(0 0 0 \/ 80%)/') > /dev/null
}
check "GTK4 gtk.css keeps the same named colors and the :root variables for libadwaita" gtk4_template_kept

if gtk_available 4.0; then
  gtk4_parses_clean() {
    local n
    n=$(gtk_parse_errors 4.0 "$work/gtk4.css")
    [[ $n == 0 ]] || { echo "  GTK4 parsing errors: $n"; cat "$work/stderr"; return 1; }
  }
  check "GTK4 loads the rendered gtk-4.0/gtk.css with zero parsing warnings" gtk4_parses_clean
else
  echo "skip GTK4 parse check: GTK4 PyGObject is not installed here"
fi

if [[ -n $matugen_bin ]]; then
  # existing_install_rethemed: an old install has the old shared gtk.css in both GTK folders and
  # the matugen config linked from the toolbox, as converge leaves it. Running matugen again,
  # as rebuild does, rewrites gtk-3.0/gtk.css from gtk-3.css and gtk-4.0/gtk.css from gtk.css.
  existing_install_rethemed() {
    local h=$work/existing home_cfg t
    home_cfg=$h/.config
    mkdir -p "$home_cfg/matugen/templates" "$home_cfg/gtk-3.0" "$home_cfg/gtk-4.0"
    ln -s "$shared/config.toml" "$home_cfg/matugen/config.toml"
    for t in "$shared"/templates/*; do ln -s "$t" "$home_cfg/matugen/templates/${t##*/}"; done
    sed -E 's/\{\{colors\.[a-z_]+\.default\.hex\}\}/#336699/g' "$shared/templates/gtk.css" \
      | tee "$home_cfg/gtk-3.0/gtk.css" > "$home_cfg/gtk-4.0/gtk.css"
    grep -q '^:root {' "$home_cfg/gtk-3.0/gtk.css" || return 1
    HOME=$h XDG_CONFIG_HOME=$home_cfg \
      "$matugen_bin" -q image "$repo/desktops/shared/wallpapers/demiarch-default.jpg" \
      --source-color-index 0 > /dev/null 2>&1 || true   # hooks for apps not installed here may fail
    ! grep -q '^:root' "$home_cfg/gtk-3.0/gtk.css" || return 1
    ! grep -Eq 'rgb\(0 0 0 / 80%\)' "$home_cfg/gtk-3.0/gtk.css" || return 1
    grep -q '^@define-color warning_fg_color rgba(0, 0, 0, 0.8);$' "$home_cfg/gtk-3.0/gtk.css" || return 1
    grep -q '^:root {' "$home_cfg/gtk-4.0/gtk.css" || return 1
    ! grep -q '{{' "$home_cfg/gtk-3.0/gtk.css" || return 1
    if gtk_available 3.0; then
      [[ $(gtk_parse_errors 3.0 "$home_cfg/gtk-3.0/gtk.css") == 0 ]] || return 1
    fi
  }
  check "existing install: the next matugen run rewrites gtk-3.0/gtk.css from gtk-3.css, GTK4 keeps :root" \
    existing_install_rethemed
else
  echo "skip existing-install re-theme check: matugen is not installed here"
fi

echo
echo "$passed passed, $failed failed"
[[ $failed == 0 ]]
