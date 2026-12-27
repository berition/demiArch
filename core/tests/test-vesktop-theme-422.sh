#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034,SC2294  # the checks are eval strings, expanded when they run
# Vesktop theme sync while Vesktop runs closed to the tray (demiArch #422).
# Uses a temporary HOME with mocked pgrep and hyprctl, so nothing touches the host.
#
#   core/tests/test-vesktop-theme-422.sh
set -uo pipefail

tests=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests/.." && pwd)
script=$repo/desktops/shared/hypr/vesktop-theme.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

pass=0 fail=0
check() {
  local name=$1
  shift
  if eval "$@"; then pass=$((pass + 1)); echo "ok   $name"
  else fail=$((fail + 1)); echo "FAIL $name"; fi
}

mkdir -p "$work/bin"
# pgrep: Vesktop runs when $MOCK/running exists.
cat > "$work/bin/pgrep" <<'MOCK'
#!/usr/bin/env bash
[[ -e $MOCK/running ]]
MOCK
# hyprctl clients -j: the clients in $MOCK/clients.json.
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
[[ ${1:-} == clients ]] || exit 1
cat "$MOCK/clients.json"
MOCK
chmod +x "$work/bin/pgrep" "$work/bin/hyprctl"

export MOCK=$work/mock
export HOME=$work/home
export XDG_STATE_HOME=$HOME/.local/state XDG_CONFIG_HOME=$HOME/.config
unset XDG_PICTURES_DIR
PATH=$work/bin:$PATH

staged=$XDG_STATE_HOME/demiarch/vesktop-theme.css
themes=$XDG_CONFIG_HOME/vesktop/themes
dest=$themes/midnight-discord.css

reset() {
  rm -rf "$HOME" "$MOCK"
  mkdir -p "$MOCK" "$XDG_STATE_HOME/demiarch" "$themes"
  echo '[]' > "$MOCK/clients.json"
  echo 'old colors' > "$dest"
}
stage() { printf '%s\n' "$1" > "$staged"; }
running() { touch "$MOCK/running"; }
clients() { printf '%s\n' "$1" > "$MOCK/clients.json"; }
unchanged() { [[ $(< "$dest") == 'old colors' ]]; }
installed() { [[ $(< "$dest") == "$1" ]]; }
no_temp_left() { ! compgen -G "$themes/.midnight-discord.css.*" >/dev/null; }

# ── matugen wiring ──
cfg=$repo/desktops/shared/matugen/config.toml
check "matugen writes the Vesktop theme outside Vesktop's themes folder" \
  'python3 -c "import tomllib,sys; t=tomllib.load(open(sys.argv[1],\"rb\"))[\"templates\"][\"vesktop\"]; sys.exit(0 if t[\"output_path\"] == \"~/.local/state/demiarch/vesktop-theme.css\" and \"vesktop-theme.sh\" in t.get(\"post_hook\", \"\") else 1)" "$cfg"'
check "no matugen output goes into Vesktop's themes folder" '! grep -q "output_path = .~/.config/vesktop/themes" "$cfg"'
for mode in floating tiling; do
  check "$mode profile links vesktop-theme.sh into ~/.config/hypr" \
    'grep -q "shared/hypr/vesktop-theme.sh:hypr/vesktop-theme.sh" "$repo/desktops/$mode/profile.conf"'
done
check "mode-common.lua installs the staged theme when a Vesktop window opens" \
  'grep -q "hl.on(\"window.open\"" "$repo/desktops/shared/hypr/mode-common.lua" && grep -q "vesktop-theme.sh open" "$repo/desktops/shared/hypr/mode-common.lua"'

# ── Vesktop not running ──
reset; stage 'new colors'
"$script" sync
check "not running: the staged theme is installed" 'installed "new colors"'
check "not running: no temporary file is left" no_temp_left
check "not running: state is stopped" '[[ $($script state) == stopped ]]'

reset; stage 'old colors'
before=$(stat -c '%Y %i' "$dest")
sleep 1
"$script" sync
check "not running: identical content is not rewritten" '[[ $(stat -c "%Y %i" "$dest") == "$before" ]]'

reset
"$script" sync
check "nothing staged: the installed theme is left alone" unchanged

# ── Vesktop running with a mapped window ──
reset; stage 'new colors'; running
clients '[{"class": "vesktop", "initialClass": "vesktop", "mapped": true, "hidden": false}]'
"$script" sync
check "mapped window: the staged theme is installed" 'installed "new colors"'
check "mapped window: state is mapped" '[[ $($script state) == mapped ]]'

reset; stage 'new colors'; running
clients '[{"class": "vesktop", "initialClass": "vesktop", "mapped": true, "tags": ["demiarch-minimized*"]}]'
"$script" sync
check "minimized to the taskbar (still mapped): the staged theme is installed" 'installed "new colors"'

reset; stage 'new colors'; running
clients '[{"class": "Vesktop", "initialClass": "vesktop", "mapped": true}]'
"$script" sync
check "mapped window with a capital-V class: the staged theme is installed" 'installed "new colors"'

reset; stage 'old colors'; running
clients '[{"class": "vesktop", "mapped": true}]'
before=$(stat -c '%Y %i' "$dest")
sleep 1
"$script" sync
check "mapped window: identical content is not rewritten" '[[ $(stat -c "%Y %i" "$dest") == "$before" ]]'

# ── Vesktop running tray-only ──
reset; stage 'new colors'; running
clients '[{"class": "firefox", "mapped": true}]'
before=$(stat -c '%Y %i' "$dest")
sleep 1
"$script" sync
check "tray-only: the themes folder is not touched" 'unchanged && [[ $(stat -c "%Y %i" "$dest") == "$before" ]]'
check "tray-only: the new theme stays staged" '[[ $(< "$staged") == "new colors" ]]'
check "tray-only: state is tray-only" '[[ $($script state) == tray-only ]]'

reset; stage 'new colors'; running
clients '[{"class": "vesktop", "initialClass": "vesktop", "mapped": false}]'
"$script" sync
check "tray-only: an unmapped Vesktop window does not count as mapped" unchanged

reset; stage 'new colors'; running
rm -f "$work/bin/hyprctl.bak"; mv "$work/bin/hyprctl" "$MOCK/hyprctl.saved"
"$script" sync
mv "$MOCK/hyprctl.saved" "$work/bin/hyprctl"
check "running and Hyprland cannot be asked: the themes folder is not touched" unchanged

# ── Flushing when a Vesktop window maps ──
reset; stage 'new colors'; running
clients '[]'
"$script" sync
check "flush: still staged while tray-only" unchanged
clients '[{"class": "vesktop", "initialClass": "vesktop", "mapped": true}]'
"$script" open
check "flush: a mapped Vesktop window installs the staged theme" 'installed "new colors"'

reset; stage 'new colors'; running
"$script" sync
"$script" open
check "flush: open installs even before Hyprland lists the new window" 'installed "new colors"'

reset; running
clients '[{"class": "vesktop", "mapped": true}]'
before=$(stat -c '%Y %i' "$dest")
sleep 1
"$script" open
check "flush: nothing staged is a no-op" 'unchanged && [[ $(stat -c "%Y %i" "$dest") == "$before" ]]'

reset; stage 'old colors'; running
before=$(stat -c '%Y %i' "$dest")
sleep 1
"$script" open
check "flush: identical content is not rewritten" '[[ $(stat -c "%Y %i" "$dest") == "$before" ]]'

reset; stage 'newest colors'; running
clients '[]'
"$script" sync
stage 'newest colors'
rm "$MOCK/running"
"$script" sync
check "flush: the next sync after Vesktop exits installs the staged theme" 'installed "newest colors"'

reset; stage 'new colors'
rm -rf "$themes"
"$script" sync
check "themes folder missing: it is created and the theme installed" 'installed "new colors"'

"$script" bogus >/dev/null 2>&1
status=$?
check "unknown command fails with usage" '(( status != 0 ))'

echo "Passed: $pass, Failed: $fail"
(( fail == 0 ))
