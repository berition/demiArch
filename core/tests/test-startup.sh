#!/usr/bin/env bash
# shellcheck disable=SC2034  # variables are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Startup manager (demiArch #162): the command line and saved list in startup.sh, launching
# enabled items onto a chosen workspace, the dry run, the last-action log, and the Startup
# entry in the dA Settings Hub registry. Mock hyprctl in a temporary HOME. No Hyprland, no display.
#
#   core/tests/test-startup.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
st=$hypr/startup.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
config=$work/home/.config/demiarch/startup.json
last_file=$work/home/.local/state/demiarch/startup-last

cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
MOCK
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_STATE_HOME=$work/home/.local/state
export XDG_RUNTIME_DIR=$work/run PATH=$work/bin:$PATH
: > "$MOCK/hyprctl"

run() { bash "$st" "$@" > "$work/out" 2> "$work/err"; }
out() { cat "$work/out"; }
err() { cat "$work/err"; }

# ─────────────────────────────────────────────────────────────────────────── defaults ──
check "defaults: status prints no items and no last action" \
  'run status && [[ $(out) == $'"'"'items: none\nlast: none'"'"' ]]'
check "defaults: nothing is written until an item is added" '[[ ! -e $config ]]'
check "defaults: list is empty" 'run list && [[ -z $(out) ]]'
check "defaults: last prints none" 'run last && [[ $(out) == none ]]'
check "login: autostart runs startup.sh apply after the session pieces" \
  'grep -q "startup.sh apply" "$hypr/autostart.lua" && grep -q "wallpaper.sh start" "$hypr/autostart.lua"'
check "login: autostart does not switch the session onto a workspace" \
  '! grep -q "dsp.focus" "$hypr/autostart.lua" && ! grep -q "workspace 3" "$hypr/autostart.lua"'

# ────────────────────────────────────────────────────────────────────────── add / list ──
run add Firefox firefox 3
check "add: Firefox is saved, enabled, on workspace 3" \
  '[[ $(out) == firefox ]] && jq -e ".items[0].id == \"firefox\" and .items[0].enabled == true and .items[0].workspace == \"3\" and .items[0].command == \"firefox\"" "$config" >/dev/null'
check "add: last action records the add" 'run last && [[ $(out) == "add firefox Firefox (firefox) on workspace 3" ]]'
run add Terminal "ghostty -e btop"
check "add: a command with spaces defaults to the current workspace" \
  '[[ $(out) == terminal ]] && jq -e ".items[1].workspace == \"current\" and .items[1].command == \"ghostty -e btop\"" "$config" >/dev/null'
run add Firefox firefox-esr 2
check "add: a second item with the same name gets a unique id" '[[ $(out) == firefox-2 ]]'
check "list: three items, tab separated" \
  'run list && [[ $(out | wc -l) == 3 ]] && out | grep -q $'"'"'^firefox\ton\t3\tFirefox\tfirefox$'"'"
run status
check "status: names each item, its workspace, and the last action" \
  'out | grep -q "firefox: on  workspace 3  Firefox  firefox" && out | grep -q "^last: add firefox-2"'

# ──────────────────────────────────────────────────────────────────── enable / workspace ──
run disable terminal
check "disable: the item stays, marked off" \
  'jq -e ".items[] | select(.id == \"terminal\") | .enabled == false" "$config" >/dev/null'
run enable terminal
check "enable: the item is on again" \
  'jq -e ".items[] | select(.id == \"terminal\") | .enabled == true" "$config" >/dev/null'
run workspace firefox current
check "workspace: Firefox now opens on the current workspace" \
  'jq -e ".items[] | select(.id == \"firefox\") | .workspace == \"current\"" "$config" >/dev/null'
run workspace firefox 5
check "workspace: Firefox can be moved to workspace 5" \
  'jq -e ".items[] | select(.id == \"firefox\") | .workspace == \"5\"" "$config" >/dev/null'
run workspace firefox 11; rc=$?
check "workspace: 11 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'
run workspace missing 2; rc=$?
check "workspace: an unknown id is refused" '[[ $rc == 1 ]]'

# ────────────────────────────────────────────────────────────────────────── apply ──
run disable terminal
: > "$MOCK/hyprctl"
run apply --dry-run
check "dry-run: prints the enabled items and starts nothing" \
  'out | grep -q "dry-run:" && out | grep -q "firefox on workspace 5: firefox" && out | grep -q "firefox-2 on workspace 2: firefox-esr" && ! out | grep -q terminal && [[ ! -s $MOCK/hyprctl ]]'
check "dry-run: last action records the dry run" 'run last && [[ $(out) == "apply --dry-run (2 items)" ]]'
: > "$MOCK/hyprctl"
run apply
check "apply: launches each enabled item, with a silent workspace rule when one is set" \
  'grep -q "hl.dsp.exec_cmd(\"firefox\", { workspace = \"5 silent\" })" "$MOCK/hyprctl" && grep -q "hl.dsp.exec_cmd(\"firefox-esr\", { workspace = \"2 silent\" })" "$MOCK/hyprctl" && ! grep -q btop "$MOCK/hyprctl"'
run enable terminal
: > "$MOCK/hyprctl"
run apply
check "apply: an item on the current workspace is launched with no workspace rule" \
  'grep -q "hl.dsp.exec_cmd(\"ghostty -e btop\")" "$MOCK/hyprctl" && ! grep -q "ghostty -e btop\", { workspace" "$MOCK/hyprctl"'
check "apply: last action records the launch" 'run last && [[ $(out) == "apply (3 items)" ]]'

# ────────────────────────────────────────────────────────────────────────── remove / reset ──
run remove firefox-2
check "remove: the second Firefox is gone" \
  '! jq -e ".items[] | select(.id == \"firefox-2\")" "$config" >/dev/null && jq -e ".items | length == 2" "$config" >/dev/null'
run reset
check "reset: the list is empty and the config file is gone" \
  '[[ ! -e $config ]] && run list && [[ -z $(out) ]]'
check "reset: last action records the reset" 'run last && [[ $(out) == reset ]]'

# ─────────────────────────────────────────────────────────────────────── settings app ──
run add Files nautilus 1
check "settings app: startup-settings.py --dump prints the items as JSON" \
  'python3 "$hypr/startup-settings.py" --dump | jq -e ".items[0].id == \"files\" and .items[0].workspace == \"1\" and .items[0].command == \"nautilus\" and .last == \"add files Files (nautilus) on workspace 1\"" >/dev/null'
check "settings app: Startup is registered in the dA Settings Hub and starts startup.sh settings" \
  'f=$repo/desktops/shared/settings-apps/demiarch-startup.desktop; desktop-file-validate "$f" && grep -qx "X-demiArch-Action=startup.sh settings" "$f" && bash "$hypr/settings.sh" list | cut -f1 | grep -qx startup'
check "settings app: startup.sh and startup-settings.py are linked in both desktop profiles" \
  'for d in standard tiling; do grep -q "shared/hypr/startup.sh:hypr/startup.sh" "$repo/desktops/$d/profile.conf" && grep -q "shared/hypr/startup-settings.py:hypr/startup-settings.py" "$repo/desktops/$d/profile.conf" || exit 1; done'
check "settings app: the window uses the shared demiArch GTK look" \
  'grep -q "import demiarch_gtk" "$hypr/startup-settings.py" && grep -q "org.demiarch.float" "$hypr/demiarch_gtk.py"'
check "settings app: there is no action that captures the current workspace layout" \
  '! grep -qiE "capture[-_ ]?(layout|workspace)|save[-_ ]layout|snapshot" "$hypr/startup.sh" "$hypr/startup-settings.py"'
check "scripts: startup.sh and this test are ShellCheck-clean at warning level" \
  'shellcheck -S warning "$st" "$repo/tests/test-startup.sh"'
check "settings app: startup-settings.py compiles" 'python3 -m py_compile "$hypr/startup-settings.py"'
check "help: startup.sh --help names the command line" \
  'run --help && out | grep -q "startup.sh status" && out | grep -q "startup.sh apply" && out | grep -q "startup.sh last"'

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
