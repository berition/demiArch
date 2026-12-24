#!/usr/bin/env bash
# shellcheck disable=SC2034  # variables are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Startup manager (demiArch #162): the command line and saved settings in startup.sh, launching
# enabled items onto a chosen workspace, start workspace and displayed workspace count, the dry
# run, the last-action log, mode-common.lua and bar.sh rendering, and the Startup entry in the
# dA Settings Hub registry. Mock hyprctl and waybar in a temporary HOME. No Hyprland, no display.
#
#   core/tests/test-startup.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
waybar=$repo/desktops/shared/waybar
st=$hypr/startup.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/home/.config/waybar" "$work/run" "$work/mock"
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
unset HYPRLAND_INSTANCE_SIGNATURE
: > "$MOCK/hyprctl"

run() { bash "$st" "$@" > "$work/out" 2> "$work/err"; }
out() { cat "$work/out"; }
err() { cat "$work/err"; }

# ─────────────────────────────────────────────────────────────────────────── defaults ──
check "defaults: status prints default workspaces, no items, and no last action"   'run status && [[ $(out) == $'"'"'start_workspace: 3\nworkspace_count: 5\nitems: none\nlast: none'"'"' ]]'
check "defaults: start-workspace defaults to 3" 'run start-workspace && [[ $(out) == 3 ]]'
check "defaults: workspace-count defaults to 5" 'run workspace-count && [[ $(out) == 5 ]]'
check "defaults: nothing is written until a setting or item is changed" '[[ ! -e $config ]]'
check "defaults: list is empty" 'run list && [[ -z $(out) ]]'
check "defaults: last prints none" 'run last && [[ $(out) == none ]]'
check "login: autostart runs startup.sh apply --login after the session pieces"   'grep -q "startup.sh apply --login" "$hypr/autostart.lua" && grep -q "wallpaper.sh start" "$hypr/autostart.lua"'
check "login: autostart does not switch the session onto a workspace"   '! grep -q "dsp.focus" "$hypr/autostart.lua" && ! grep -q "workspace 3" "$hypr/autostart.lua"'

# ────────────────────────────────────────────────────────────────────────── add / list ──
run add Firefox firefox 3
check "add: Firefox is saved, enabled, on workspace 3"   '[[ $(out) == firefox ]] && jq -e ".items[0].id == \"firefox\" and .items[0].enabled == true and .items[0].workspace == \"3\" and .items[0].command == \"firefox\"" "$config" >/dev/null'
check "add: last action records the add" 'run last && [[ $(out) == "add firefox Firefox (firefox) on workspace 3" ]]'
run add Terminal "ghostty -e btop"
check "add: a command with spaces defaults to the current workspace"   '[[ $(out) == terminal ]] && jq -e ".items[1].workspace == \"current\" and .items[1].command == \"ghostty -e btop\"" "$config" >/dev/null'
run add Firefox firefox-esr 2
check "add: a second item with the same name gets a unique id" '[[ $(out) == firefox-2 ]]'
check "list: three items, tab separated"   'run list && [[ $(out | wc -l) == 3 ]] && out | grep -q $'"'"'^firefox\ton\t3\tFirefox\tfirefox$'"'"
run status
check "status: names workspace options, each item, its workspace, and the last action"   'out | grep -q "^start_workspace: 3$" && out | grep -q "^workspace_count: 5$" && out | grep -q "firefox: on  workspace 3  Firefox  firefox" && out | grep -q "^last: add firefox-2"'

# ─────────────────────────────────────────────────────────────── start / count options ──
run start-workspace 2
check "start-workspace: saves 2 and preserves items"   'run start-workspace && [[ $(out) == 2 ]] && jq -e ".start_workspace == 2 and (.items | length) == 3" "$config" >/dev/null'
check "start-workspace: last action records the change" 'run last && [[ $(out) == "start-workspace 2" ]]'
run start-workspace 0; rc=$?
check "start-workspace: 0 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'
run start-workspace 11; rc=$?
check "start-workspace: 11 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'

run workspace-count 7
check "workspace-count: saves 7 and preserves start_workspace and items"   'run workspace-count && [[ $(out) == 7 ]] && jq -e ".workspace_count == 7 and .start_workspace == 2 and (.items | length) == 3" "$config" >/dev/null'
check "workspace-count: last action records the change" 'run last && [[ $(out) == "workspace-count 7" ]]'
run workspace-count 0; rc=$?
check "workspace-count: 0 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'
run workspace-count 11; rc=$?
check "workspace-count: 11 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'

# ──────────────────────────────────────────────────────────────────── enable / workspace ──
run disable terminal
check "disable: the item stays, marked off"   'jq -e ".items[] | select(.id == \"terminal\") | .enabled == false" "$config" >/dev/null'
run enable terminal
check "enable: the item is on again"   'jq -e ".items[] | select(.id == \"terminal\") | .enabled == true" "$config" >/dev/null'
run workspace firefox current
check "workspace: Firefox now opens on the current workspace"   'jq -e ".items[] | select(.id == \"firefox\") | .workspace == \"current\"" "$config" >/dev/null'
run workspace firefox 5
check "workspace: Firefox can be moved to workspace 5"   'jq -e ".items[] | select(.id == \"firefox\") | .workspace == \"5\"" "$config" >/dev/null'
run workspace firefox 11; rc=$?
check "workspace: 11 is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'
run workspace missing 2; rc=$?
check "workspace: an unknown id is refused" '[[ $rc == 1 ]]'

# ────────────────────────────────────────────────────────────────────────── apply ──
run disable terminal
: > "$MOCK/hyprctl"
before_last=$(cat "$last_file")
run apply --dry-run
check "dry-run: prints the enabled items and starts nothing"   'out | grep -q "dry-run:" && out | grep -q "firefox on workspace 5: firefox" && out | grep -q "firefox-2 on workspace 2: firefox-esr" && ! out | grep -q terminal && [[ ! -s $MOCK/hyprctl ]]'
check "dry-run: does not overwrite last action or mutate state" 'run last && [[ $(out) == "$before_last" ]]'
: > "$MOCK/hyprctl"
run apply --login
check "apply --login: launches each enabled item without overwriting last action"   'grep -q "hl.dsp.exec_cmd(\"firefox\", { workspace = \"5 silent\" })" "$MOCK/hyprctl" && grep -q "hl.dsp.exec_cmd(\"firefox-esr\", { workspace = \"2 silent\" })" "$MOCK/hyprctl" && ! grep -q btop "$MOCK/hyprctl" && run last && [[ $(out) == "$before_last" ]]'
run enable terminal
: > "$MOCK/hyprctl"
run apply
check "apply: an item on the current workspace is launched with no workspace rule"   'grep -q "hl.dsp.exec_cmd(\"ghostty -e btop\")" "$MOCK/hyprctl" && ! grep -q "ghostty -e btop\", { workspace" "$MOCK/hyprctl"'
check "apply: last action records the launch" 'run last && [[ $(out) == "apply (3 items)" ]]'
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
[[ $* == *firefox-esr* ]] && exit 1
exit 0
MOCK
chmod +x "$work/bin/hyprctl"
: > "$MOCK/hyprctl"
run apply
check "apply: failed launches are not counted in the launch total" 'run last && [[ $(out) == "apply (2 items)" ]]'
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
MOCK
chmod +x "$work/bin/hyprctl"

# ──────────────────────────────────────────────────────────── mode-common.lua & bar.sh ──
probe_lua() {
  local d=$1 lua_home=$work/lua-$1
  mkdir -p "$lua_home/.config/hypr"
  cp "$hypr"/*.lua "$lua_home/.config/hypr/"
  cp "$repo/desktops/$d/mode.lua" "$lua_home/.config/hypr/mode.lua"
  cat > "$lua_home/probe.lua" <<'LUA'
local handlers, dispatched, rules = {}, {}, {}
local function stub(name)
  return setmetatable({}, {
    __index = function(_, k) return stub(name .. "." .. k) end,
    __call = function(_, ...) return { call = name, args = { ... } } end,
  })
end
hl = setmetatable({}, {
  __index = function(_, k)
    if k == "on" then
      return function(event, fn) handlers[event] = handlers[event] or {}; table.insert(handlers[event], fn) end
    elseif k == "dispatch" then
      return function(d) table.insert(dispatched, d) end
    elseif k == "workspace_rule" then
      return function(r) if r.persistent then table.insert(rules, tostring(r.workspace)) end end
    elseif k == "get_config" then
      return function() return nil end
    end
    return stub("hl." .. k)
  end,
})
local lua_home = ...
package.path = lua_home .. "/.config/hypr/?.lua;" .. package.path; require("mode")
print("persistent: " .. table.concat(rules, ","))
local function fire(ev)
  dispatched = {}
  for _, fn in ipairs(handlers[ev] or {}) do fn() end
  local out = {}
  for _, d in ipairs(dispatched) do
    local a = d.args and d.args[1]
    out[#out+1] = tostring(d.call) .. (type(a) == "table" and a.workspace and ("=" .. tostring(a.workspace)) or "")
  end
  return table.concat(out, ",")
end
print("start: " .. fire("hyprland.start"))
print("reload: " .. fire("config.reloaded"))
LUA
  HOME=$lua_home XDG_CONFIG_HOME=$XDG_CONFIG_HOME lua "$lua_home/probe.lua" "$lua_home"
}

check "mode-common.lua: custom start_workspace (2) and workspace_count (7) apply in both modes" '
  for d in floating tiling; do
    res=$(probe_lua "$d")
    grep -qx "persistent: 1,2,3,4,5,6,7" <<< "$res" || exit 1
    grep -qx "start: hl.dsp.focus=2" <<< "$res" || exit 1
    grep -qx "reload: " <<< "$res" || exit 1
  done
'

cp "$waybar/config.jsonc" "$waybar/clock-locale.sh" "$waybar/style.css" "$work/home/.config/waybar/"
cat > "$work/bin/waybar" <<MOCK
#!/bin/sh
printf '%s\n' "\$*" > "$work/waybar-args"
MOCK
printf '#!/bin/sh\nexit 1\n' > "$work/bin/pgrep"
chmod +x "$work/bin/waybar" "$work/bin/pgrep"

check "bar.sh: renders persistent-workspaces for custom workspace_count (7) as valid JSON" '
  rm -f "$work/waybar-args" "$work/run/demiarch-waybar-config.jsonc"
  bash "$hypr/bar.sh" start
  sleep 0.3
  grep -q -- "-c $work/run/demiarch-waybar-config.jsonc" "$work/waybar-args" &&
  sed "s|^ *//.*||" "$work/run/demiarch-waybar-config.jsonc" | jq -e ".[1][\"hyprland/workspaces\"][\"persistent-workspaces\"][\"*\"] == [1,2,3,4,5,6,7]" >/dev/null
'

check "bar.sh: restart respects bar.hide even when runtime hidden state is absent" '
  : > "$work/pkill-log"
  printf "running\n" > "$work/waybar-running"
  cat > "$work/bin/pgrep" <<PGREP
#!/bin/sh
[ -f "$work/waybar-running" ]
PGREP
  cat > "$work/bin/pkill" <<PKILL
#!/bin/sh
printf "%s\n" "\$*" >> "$work/pkill-log"
case "\$*" in
  *-USR1*) exit 0 ;;
  *) rm -f "$work/waybar-running"; exit 0 ;;
esac
PKILL
  chmod +x "$work/bin/pgrep" "$work/bin/pkill"
  rm -f "$work/run/demiarch-bar.hidden"
  touch "$work/home/.config/hypr/bar.hide"
  bash "$hypr/bar.sh" restart
  rc=$?
  rm -f "$work/home/.config/hypr/bar.hide" "$work/waybar-running" "$work/bin/pkill"
  printf "#!/bin/sh\nexit 1\n" > "$work/bin/pgrep"
  chmod +x "$work/bin/pgrep"
  [[ $rc == 0 ]] && grep -q -- "-USR1" "$work/pkill-log" && [[ -e "$work/run/demiarch-bar.hidden" ]]
'

# ────────────────────────────────────────────────────────────────────────── remove / reset ──
run remove firefox-2
check "remove: the second Firefox is gone"   '! jq -e ".items[] | select(.id == \"firefox-2\")" "$config" >/dev/null && jq -e ".items | length == 2" "$config" >/dev/null'
run reset
check "reset: the list is empty, workspace options return to defaults, and the config file is gone"   '[[ ! -e $config ]] && run list && [[ -z $(out) ]] && run start-workspace && [[ $(out) == 3 ]] && run workspace-count && [[ $(out) == 5 ]]'
check "reset: last action records the reset" 'run last && [[ $(out) == reset ]]'
check "mode-common.lua: after reset, defaults stay workspace 3 and 5 persistent workspaces" '
  for d in floating tiling; do
    res=$(probe_lua "$d")
    grep -qx "persistent: 1,2,3,4,5" <<< "$res" || exit 1
    grep -qx "start: hl.dsp.focus=3" <<< "$res" || exit 1
    grep -qx "reload: " <<< "$res" || exit 1
  done
'

# ─────────────────────────────────────────────────────────────────────── settings app ──
run start-workspace 4
run workspace-count 3
run add Files nautilus 1
check "settings app: startup-settings.py --dump prints workspace options and items as JSON"   'python3 "$hypr/startup-settings.py" --dump | jq -e ".start_workspace == 4 and .workspace_count == 3 and .items[0].id == \"files\" and .items[0].workspace == \"1\" and .items[0].command == \"nautilus\" and .last == \"add files Files (nautilus) on workspace 1\"" >/dev/null'
check "settings app: Startup is registered in the dA Settings Hub and starts startup.sh settings"   'f=$repo/desktops/shared/settings-apps/demiarch-startup.desktop; desktop-file-validate "$f" && grep -qx "X-demiArch-Action=startup.sh settings" "$f" && bash "$hypr/settings.sh" list | cut -f1 | grep -qx startup'
check "settings app: startup.sh and startup-settings.py are linked in both desktop profiles"   'for d in floating tiling; do grep -q "shared/hypr/startup.sh:hypr/startup.sh" "$repo/desktops/$d/profile.conf" && grep -q "shared/hypr/startup-settings.py:hypr/startup-settings.py" "$repo/desktops/$d/profile.conf" || exit 1; done'
check "settings app: the window uses the shared demiArch GTK look"   'grep -q "import demiarch_gtk" "$hypr/startup-settings.py" && grep -q "org.demiarch.float" "$hypr/demiarch_gtk.py"'
check "settings app: there is no action that captures the current workspace layout"   '! grep -qiE "capture[-_ ]?(layout|workspace)|save[-_ ]layout|snapshot" "$hypr/startup.sh" "$hypr/startup-settings.py"'
check "scripts: startup.sh, bar.sh, and this test are ShellCheck-clean at warning level"   'shellcheck -S warning "$st" "$hypr/bar.sh" "$repo/tests/test-startup.sh"'
check "settings app: startup-settings.py compiles" 'python3 -m py_compile "$hypr/startup-settings.py"'
check "help: startup.sh --help names the command line"   'run --help && out | grep -q "startup.sh status" && out | grep -q "startup.sh start-workspace" && out | grep -q "startup.sh workspace-count" && out | grep -q "startup.sh apply" && out | grep -q "startup.sh last"'

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
