#!/usr/bin/env bash
# Install and converge seed the swaync panel-offset CSS before swaync can start (#384).
set -uo pipefail

tests_directory=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
unset DEMIARCH_DRY_RUN XDG_PICTURES_DIR
HOME="$work/home"; USER=$(id -un)
export HOME USER DEMIARCH_ROOT="$repo" PYTHONDONTWRITEBYTECODE=1
export DEMIARCH_USER="$USER" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
cfg=$HOME/.config/swaync
offset=$cfg/demiarch-panel-offset.css
mkdir -p "$cfg"

# shellcheck source=/dev/null
source "$repo/lib/common.sh"
# shellcheck source=/dev/null
source "$repo/lib/desktop.sh"

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then
    printf 'ok   %s\n' "$name"
    passed=$(( passed + 1 ))
  else
    printf 'FAIL %s\n' "$name"
    [[ -s $work/out ]] && cat "$work/out"
    failed=$(( failed + 1 ))
  fi
}
reset_home() {
  rm -rf "$HOME"
  mkdir -p "$cfg"
  cp "$repo/desktops/shared/swaync/colors.css" "$cfg/colors.css"
}
run() { : > "$work/out"; "$@" > "$work/out" 2>&1; }
profile() {
    # shellcheck disable=SC2329  # called by desktop_link_profile
  (
    desktop_profile_links() { printf '%s\n' 'shared/swaync/style.css:swaync/style.css'; }
    desktop_link_profile "$1"
  )
}
load_css() {
  [[ -e $cfg/style.css ]] || ln -s "$repo/desktops/shared/swaync/style.css" "$cfg/style.css"
  python3 - "$cfg/style.css" <<'PY'
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
errors = []
p = Gtk.CssProvider()
p.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
p.load_from_path(sys.argv[1])
assert not errors, f"CSS parse errors: {errors}"
PY
}
seeded() { [[ -f $offset && ! -L $offset && $(stat -c %u "$offset") == "$(id -u)" ]]; }
dry() { ( export DEMIARCH_DRY_RUN=1; "$@" ); }

reset_home
check "desktop profile: dry run succeeds" run dry profile floating
check "desktop profile: dry run leaves the offset file missing" test ! -e "$offset"
check "colors setup: dry run succeeds" run dry desktop_colors_setup
check "colors setup: dry run leaves the offset file missing" test ! -e "$offset"

for entry in floating tiling colors; do
  reset_home
  if [[ $entry == colors ]]; then
    check "$entry: seeding succeeds with only colors.css present" run desktop_colors_setup
  else
    check "$entry: seeding succeeds with only colors.css present" run profile "$entry"
  fi
  check "$entry: per-user offset file exists" seeded
  check "$entry: Gtk.CssProvider loads style.css without error" run load_css
  before=$(stat -c '%i %Y' "$offset"; cat "$offset")
  check "$entry: running colors setup again succeeds" run desktop_colors_setup
  check "$entry: running profile links again succeeds" run profile floating
  after=$(stat -c '%i %Y' "$offset"; cat "$offset")
  check "$entry: repeated seeding keeps the same file" test "$before" = "$after"

  printf '%s\n' '/* existing notification offset */' '.floating-notifications { padding-right: 321px; }' > "$offset"
  cp "$offset" "$work/existing"
  inode=$(stat -c %i "$offset")
  check "$entry: colors setup runs with an existing offset" run desktop_colors_setup
  check "$entry: profile links run with an existing offset" run profile floating
  check "$entry: existing offset file is preserved" cmp -s "$offset" "$work/existing"
  check "$entry: existing offset file is not replaced" test "$inode" = "$(stat -c %i "$offset")"
  check "$entry: Gtk.CssProvider loads the preserved offset" run load_css
  leftovers=$(find "$cfg" -maxdepth 1 -name '.demiarch-panel-offset-*')
  check "$entry: no temporary offset files remain" test -z "$leftovers"
done

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
