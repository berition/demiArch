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
# apply starts "startup.sh place-windows" in the background, and it watches for
# DEMIARCH_STARTUP_PLACE_SECONDS (120 by default). Keep that watch short, and stop any watcher
# still running for this test's runtime directory on exit, so the test never leaves one behind.
export DEMIARCH_STARTUP_PLACE_SECONDS=0
stop_place_watchers() {
  local proc pid
  for proc in /proc/[0-9]*; do
    pid=${proc#/proc/}
    [[ -r $proc/cmdline ]] || continue
    tr '\0' ' ' < "$proc/cmdline" 2>/dev/null | grep -q 'startup\.sh place-windows' || continue
    tr '\0' '\n' < "$proc/environ" 2>/dev/null | grep -qxF "XDG_RUNTIME_DIR=$work/run" || continue
    kill "$pid" 2>/dev/null || true
  done
}
trap 'stop_place_watchers; rm -rf "$work"' EXIT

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
check "apply --login: launches each enabled item without overwriting last action"   'grep -Eq "hl.dsp.exec_cmd\(\"bash [^\"]*startup\.sh run-marked 5 [0-9]+ firefox\", \{ workspace = \"5 silent\" \}\)" "$MOCK/hyprctl" && grep -Eq "hl.dsp.exec_cmd\(\"bash [^\"]*startup\.sh run-marked 2 [0-9]+ firefox-esr\", \{ workspace = \"2 silent\" \}\)" "$MOCK/hyprctl" && ! grep -q btop "$MOCK/hyprctl" && run last && [[ $(out) == "$before_last" ]]'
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

cp "$waybar/updates.sh" "$work/home/.config/waybar/"
cat > "$work/bin/waybar" <<MOCK
#!/bin/sh
printf '%s\n' "\$*" > "$work/waybar-args"
MOCK
printf '#!/bin/sh\nexit 1\n' > "$work/bin/pgrep"
chmod +x "$work/bin/waybar" "$work/bin/pgrep"

check "bar.sh: status reports custom workspace_count (7) from startup.json" '
  bash "$hypr/bar.sh" status --json | jq -e ".workspace_count == 7 and .bar_height == 44" >/dev/null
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
  [[ $rc == 0 ]] && ! grep -q -- "-USR1" "$work/pkill-log" && [[ -e "$work/run/demiarch-bar.hidden" ]]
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

# ───────────────────────────────────────── Startup apps / Startup commands (#205) ──
# Isolated application directories: user, system, and the user Flatpak exports.
apps_root=$work/apps
user_apps=$apps_root/user/applications
sys_apps=$apps_root/system/applications
flatpak_apps=$apps_root/user/flatpak/exports/share/applications
mkdir -p "$user_apps/kde" "$sys_apps" "$flatpak_apps" "$apps_root/bin"
printf '#!/bin/sh\nexit 0\n' > "$apps_root/bin/da205-tool"
chmod +x "$apps_root/bin/da205-tool"
export PATH=$apps_root/bin:$PATH
desktop() { # desktop FILE  then lines on stdin
  cat > "$1"
}
desktop "$sys_apps/da205-music.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Music Player
Exec=da205-tool --play --flag %U
Icon=music
EOF
desktop "$user_apps/da205-music.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Music Player
Exec=da205-tool --user-override %U
EOF
desktop "$sys_apps/da205-system-only.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=System Only
Exec=da205-tool --system
EOF
desktop "$user_apps/da205-hidden.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Hidden App
Exec=da205-tool
Hidden=true
EOF
desktop "$sys_apps/da205-hidden.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Hidden App System
Exec=da205-tool
EOF
desktop "$user_apps/da205-nodisplay.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=No Display
Exec=da205-tool
NoDisplay=true
EOF
desktop "$user_apps/da205-quoted.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Quoted Args
Exec=da205-tool "two words" "say \"hi\"" 100%% %f --file=%F end
EOF
desktop "$user_apps/da205-icon.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Icon Code
Icon=my-icon
Exec=da205-tool %i %c %k
EOF
desktop "$user_apps/da205-term.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Terminal App
Exec=da205-tool --tui "a b"
Terminal=true
EOF
desktop "$user_apps/da205-tryexec-missing.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=TryExec Missing
Exec=da205-tool
TryExec=da205-not-installed
EOF
desktop "$user_apps/da205-binary-missing.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Binary Missing
Exec=da205-not-installed --x
EOF
desktop "$user_apps/da205-gnome-only.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=GNOME Only
Exec=da205-tool
OnlyShowIn=GNOME;
EOF
desktop "$user_apps/da205-hypr-only.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Hyprland Only
Exec=da205-tool
OnlyShowIn=Hyprland;
EOF
desktop "$user_apps/da205-not-hypr.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Not In Hyprland
Exec=da205-tool
NotShowIn=Hyprland;
EOF
desktop "$user_apps/da205-link.desktop" <<'EOF'
[Desktop Entry]
Type=Link
Name=A Link
URL=https://example.com
EOF
desktop "$user_apps/kde/da205-nested.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Nested App
Exec=da205-tool --nested
EOF
desktop "$flatpak_apps/org.example.Flat.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Flatpak App
Exec=da205-tool run --branch=stable org.example.Flat @@u %u @@
EOF

printf '#!/bin/sh\nexit 0\n' > "$work/bin/ghostty"
chmod +x "$work/bin/ghostty"
apps_env() {
  XDG_DATA_HOME=$apps_root/user XDG_DATA_DIRS=$apps_root/system XDG_CURRENT_DESKTOP=Hyprland \
    bash "$st" "$@" > "$work/out" 2> "$work/err"
}
apps_env apps
check "apps: lists user, system, nested, and Flatpak export entries" \
  'out | grep -q "^da205-music.desktop	" && out | grep -q "^da205-system-only.desktop	System Only	da205-tool --system$" && out | grep -q "^kde-da205-nested.desktop	Nested App	da205-tool --nested$" && out | grep -q "^org.example.Flat.desktop	Flatpak App	"'
check "apps: the user entry overrides the system entry with the same id" \
  'out | grep -q "^da205-music.desktop	Music Player	da205-tool --user-override$" && [[ $(out | grep -c "^da205-music.desktop	") == 1 ]]'
check "apps: a Hidden user entry hides the system entry with the same id" '! out | grep -q "da205-hidden"'
check "apps: NoDisplay entries are left out" '! out | grep -q "da205-nodisplay"'
check "apps: entries whose TryExec program is missing are left out" '! out | grep -q "da205-tryexec-missing"'
check "apps: entries whose executable is missing are left out" '! out | grep -q "da205-binary-missing"'
check "apps: OnlyShowIn for another desktop is left out, OnlyShowIn=Hyprland is kept" \
  '! out | grep -q "da205-gnome-only" && out | grep -q "^da205-hypr-only.desktop	"'
check "apps: NotShowIn=Hyprland is left out" '! out | grep -q "da205-not-hypr"'
check "apps: entries that are not Type=Application are left out" '! out | grep -q "da205-link"'
check "apps: field codes are removed and quoted arguments keep their spaces" \
  'out | grep -qxF "da205-quoted.desktop	Quoted Args	da205-tool '\''two words'\'' '\''say \"hi\"'\'' 100% --file= end"'
check "apps: %i, %c, and %k expand to the icon, name, and desktop file" \
  'out | grep -qF "da205-icon.desktop	Icon Code	da205-tool --icon my-icon '\''Icon Code'\'' $user_apps/da205-icon.desktop"'
check "apps: Terminal=true entries run inside ghostty" \
  'out | grep -qxF "da205-term.desktop	Terminal App	ghostty -e da205-tool --tui '\''a b'\''"'
check "apps: Flatpak field codes (@@u, %u, @@) are removed" \
  'out | grep -qxF "org.example.Flat.desktop	Flatpak App	da205-tool run --branch=stable org.example.Flat"'
check "apps: sorted by name" '[[ $(out | cut -f2) == "$(out | cut -f2 | sort -f)" ]]'
XDG_DATA_HOME=$apps_root/user XDG_DATA_DIRS=$apps_root/system XDG_CURRENT_DESKTOP='' python3 "$hypr/startup-settings.py" --apps > "$work/out"
check "apps: with no current desktop set, OnlyShowIn entries are still listed" 'grep -q "^da205-gnome-only.desktop	" "$work/out"'

# Legacy config written before the split: no kind on its items.
rm -f "$config"
mkdir -p "$(dirname "$config")"
cat > "$config" <<'EOF'
{"start_workspace":3,"workspace_count":5,"items":[{"id":"legacy","name":"Legacy","command":"legacy-cmd","enabled":true,"workspace":"4"},{"id":"legacy-off","name":"Legacy Off","command":"legacy-off","enabled":false,"workspace":"current"}]}
EOF
run list
check "legacy: list output is unchanged for entries saved before the split" \
  '[[ $(out) == "$(printf "legacy\ton\t4\tLegacy\tlegacy-cmd\nlegacy-off\toff\tcurrent\tLegacy Off\tlegacy-off")" ]]'
run items
check "legacy: items reports entries without a kind as commands" \
  'jq -e "length == 2 and all(.[]; .kind == \"command\")" "$work/out" >/dev/null'
python3 "$hypr/startup-settings.py" --dump > "$work/dump"
check "legacy: --dump shows entries without a kind as Startup commands" \
  'jq -e ".items[0].id == \"legacy\" and .items[0].kind == \"command\" and .items[0].desktop_id == \"\" and .items[0].workspace == \"4\" and .items[1].enabled == false" "$work/dump" >/dev/null'
run edit legacy "Legacy Edited" "legacy-cmd --new"
check "legacy: a legacy entry can be edited as a startup command" \
  'jq -e ".items[0].name == \"Legacy Edited\" and .items[0].command == \"legacy-cmd --new\" and .items[0].kind == \"command\" and .items[0].workspace == \"4\" and .items[0].id == \"legacy\"" "$config" >/dev/null'

apps_env add-app da205-music 2
check "add-app: saves the app name and the command from its .desktop entry" \
  '[[ $(out) == music-player ]] && jq -e ".items[2].id == \"music-player\" and .items[2].kind == \"app\" and .items[2].desktop == \"da205-music.desktop\" and .items[2].command == \"da205-tool --user-override\" and .items[2].workspace == \"2\" and .items[2].enabled == true" "$config" >/dev/null'
check "add-app: last action records the app" 'run last && [[ $(out) == "add-app music-player Music Player (da205-music.desktop) on workspace 2" ]]'
apps_env add-app da205-music.desktop; rc=$?
check "add-app: adding the same app twice is refused" '[[ $rc == 1 ]] && err | grep -q "already a startup app" && jq -e ".items | length == 3" "$config" >/dev/null'
apps_env add-app da205-does-not-exist; rc=$?
check "add-app: an unknown desktop id is refused" '[[ $rc == 1 ]] && err | grep -q "no installed application"'
apps_env add-app da205-hidden; rc=$?
check "add-app: a hidden application is refused" '[[ $rc == 1 ]]'
apps_env add-app ""; rc=$?
check "add-app: a missing desktop id is refused" '[[ $rc == 1 ]] && err | grep -q "needs the desktop id"'
apps_env add-app da205-term 11; rc=$?
check "add-app: an invalid workspace is refused" '[[ $rc == 1 ]] && err | grep -q "1 to 10"'
apps_env add-app da205-term
check "add-app: defaults to the current workspace and keeps the terminal wrapper" \
  '[[ $(out) == terminal-app ]] && jq -e ".items[3].workspace == \"current\" and .items[3].command == \"ghostty -e da205-tool --tui '\''a b'\''\"" "$config" >/dev/null'
apps_env add-app org.example.Flat 5
check "add-app: a Flatpak export can be added by id without .desktop" \
  'jq -e ".items[4].kind == \"app\" and .items[4].desktop == \"org.example.Flat.desktop\" and .items[4].workspace == \"5\"" "$config" >/dev/null'

run edit terminal-app X Y; rc=$?
check "edit: a startup app cannot be edited as a command" '[[ $rc == 1 ]] && err | grep -q "startup app"'
run add Script "echo one" 1
run edit script "Script Two" "echo two"
check "edit: changes the name and command of a startup command and keeps its id and workspace" \
  'jq -e ".items[] | select(.id == \"script\") | .name == \"Script Two\" and .command == \"echo two\" and .workspace == \"1\" and .kind == \"command\"" "$config" >/dev/null'
check "edit: last action records the edit" 'run last && [[ $(out) == "edit script Script Two (echo two)" ]]'
run edit script "" "echo three"; rc=$?
check "edit: an empty name is refused" '[[ $rc == 1 ]]'
run edit script "Script" ""; rc=$?
check "edit: an empty command is refused" '[[ $rc == 1 ]]'
run edit missing A B; rc=$?
check "edit: an unknown id is refused" '[[ $rc == 1 ]]'
run disable music-player
run workspace terminal-app 7
run remove flatpak-app
check "toggle/workspace/remove: startup apps can be turned off, moved, and removed" \
  'jq -e "(.items[] | select(.id == \"music-player\") | .enabled == false) and (.items[] | select(.id == \"terminal-app\") | .workspace == \"7\") and (.items | map(.id == \"flatpak-app\") | any | not)" "$config" >/dev/null'
run apply --dry-run
check "apply: dry run plans startup apps and commands together" \
  'out | grep -q "terminal-app on workspace 7: ghostty -e da205-tool --tui" && out | grep -q "script on workspace 1: echo two" && ! out | grep -q music-player'
python3 "$hypr/startup-settings.py" --dump > "$work/dump"
check "dump: items carry kind and desktop_id, and legacy entries stay commands" \
  'jq -e "(.items[] | select(.id == \"music-player\") | .kind == \"app\" and .desktop_id == \"da205-music.desktop\" and .enabled == false) and (.items[] | select(.id == \"script\") | .kind == \"command\" and .desktop_id == \"\") and (.items[] | select(.id == \"legacy\") | .kind == \"command\")" "$work/dump" >/dev/null'
run list
check "list: still five tab-separated columns with apps and commands" '[[ $(out | awk -F "\t" "{ print NF }" | sort -u) == 5 ]]'

check "settings app: the window has Startup apps and Startup commands sections" \
  'grep -q "label=\"Startup apps\"" "$hypr/startup-settings.py" && grep -q "label=\"Startup commands\"" "$hypr/startup-settings.py" && grep -q "\"add-app\"" "$hypr/startup-settings.py" && grep -q "\"edit\"" "$hypr/startup-settings.py"'
check "help: startup.sh --help names apps, add-app, edit, and items" \
  'run --help && out | grep -q "startup.sh apps" && out | grep -q "startup.sh add-app" && out | grep -q "startup.sh edit" && out | grep -q "startup.sh items"'

# The Startup app card shows the desktop id next to the command. item_card reads the
# normalized item from read_items(), so build one card headless and read its labels.
card_labels() {
  python3 - "$hypr" <<'PY'
import importlib.util, sys
hypr = sys.argv[1]
sys.path.insert(0, hypr)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
spec = importlib.util.spec_from_file_location("startup_settings", hypr + "/startup-settings.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
dg.init()
app = ss.StartupSettings.__new__(ss.StartupSettings)
app.dg, app.Gtk = dg, Gtk
app.loading = True
items = {i["id"]: i for i in ss.read_items()}
def labels(widget, out):
    if isinstance(widget, Gtk.Label):
        out.append(widget.get_text())
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            labels(child, out)
    return out
for item_id in ("music-player", "legacy"):
    print(item_id + ": " + " | ".join(labels(app.item_card(items[item_id]), [])))
PY
}
if [[ -n ${DISPLAY:-} ]] && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  card_labels > "$work/cards" 2>/dev/null
elif command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a bash -c "$(declare -f card_labels); hypr=$hypr; card_labels" > "$work/cards" 2>/dev/null
else
  : > "$work/cards"
fi
check "settings app: a Startup app card shows its desktop_id next to the command" \
  'grep -qF "music-player: Music Player | da205-music.desktop  ·  da205-tool --user-override" "$work/cards"'
check "settings app: a Startup command card shows only its command" \
  'grep -q "^legacy: Legacy Edited | legacy-cmd --new |" "$work/cards"'

# demiArch #253: the two top add buttons are replaced by + buttons at the bottom of the
# Startup apps and Startup commands sections, and each add form has an Add button across
# from its workspace selector that saves the new item. Build the window headless and drive it.
ui_253() {
  python3 - "$hypr" "$config" <<'PY'
import importlib.util, json, sys
hypr, config = sys.argv[1], sys.argv[2]
sys.path.insert(0, hypr)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
spec = importlib.util.spec_from_file_location("startup_settings", hypr + "/startup-settings.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
dg.init()
app = ss.StartupSettings(dg, Gtk)
app.win.show_all()

def buttons(widget, out):
    if isinstance(widget, Gtk.Button):
        out.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            buttons(child, out)
    return out

def descendants(widget):
    out = [widget]
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            out += descendants(child)
    return out

def card_of(widget):
    parent = widget.get_parent()
    while parent is not None:
        if parent.get_style_context().has_class("demiarch-card"):
            return parent
        parent = parent.get_parent()
    return None

def section_title(card):
    for child in card.get_children():
        if isinstance(child, Gtk.Label):
            return child.get_text()
    return ""

def bottom_of_section(button, title):
    card = card_of(button)
    if card is None or section_title(card) != title:
        return False
    return card.get_children()[-1] is button

def across_from(combo, button):
    row = combo.get_parent()
    if row is None or button.get_parent() is not row:
        return False
    kids = row.get_children()
    return (kids.index(button) > kids.index(combo)
            and row.child_get_property(button, "pack-type") == Gtk.PackType.END)

def state(step):
    header = [b.get_label() for b in app.win.header.get_children() if isinstance(b, Gtk.Button)]
    content = [b.get_label() for b in buttons(app.win.content, [])]
    print(f"{step}: header={','.join(header)}"
          f" plus={content.count('+')}"
          f" top_add_labels={sum(1 for b in content + header if b in ('Add app', 'Add command'))}"
          f" search={app.app_search.is_visible()} picker={app.picker.is_visible()}"
          f" command_form={app.add_name.is_visible()}"
          f" app_add={app.app_add_confirm.is_visible()}"
          f" command_add={app.command_add_confirm.is_visible()}")

def saved():
    try:
        with open(config) as fh:
            return {i.get("id"): i for i in json.load(fh).get("items", [])}
    except (OSError, ValueError):
        return {}

state("default")
print("default: app_plus_bottom=" + str(bottom_of_section(app.add_app_button, "Startup apps"))
      + " app_plus_label=" + str(app.add_app_button.get_label())
      + " command_plus_bottom=" + str(bottom_of_section(app.add_command_button, "Startup commands"))
      + " command_plus_label=" + str(app.add_command_button.get_label()))

app.add_app_button.clicked()
state("app-open")
print("app-open: add_across=" + str(across_from(app.app_workspace, app.app_add_confirm))
      + " add_label=" + str(app.app_add_confirm.get_label())
      + " plus_still_bottom=" + str(bottom_of_section(app.add_app_button, "Startup apps")))
row = next((r for r in app.picker.get_children()
            if r.app["desktop"] == "da205-system-only.desktop"), None)
if row is not None:
    app.picker.select_row(row)
    app.on_app_activated(app.picker, row)
app.app_search.emit("activate")
before = set(saved())
state("app-selected")
print("app-selected: selected=" + str(app.selected_app() is not None)
      + " saved=" + str("system-only" in saved())
      + " picker_open=" + str(app.picker.is_visible()))
app.app_workspace.set_active_id("4")
app.app_add_confirm.clicked()
state("app-added")
item = saved().get("system-only", {})
print("app-added: saved=" + str("system-only" in saved())
      + " workspace=" + str(item.get("workspace"))
      + " new=" + str(set(saved()) - before == {"system-only"}))

app.add_app_button.clicked()
state("app-reopen")
app.add_app_button.clicked()
state("app-closed-again")

app.add_command_button.clicked()
state("command-open")
print("command-open: add_across=" + str(across_from(app.add_workspace, app.command_add_confirm))
      + " add_label=" + str(app.command_add_confirm.get_label())
      + " plus_still_bottom=" + str(bottom_of_section(app.add_command_button, "Startup commands")))
app.add_name.set_text("UI command")
app.add_command.set_text("echo ui")
app.add_workspace.set_active_id("6")
state("command-filled")
print("command-filled: saved=" + str("ui-command" in saved()))
app.command_add_confirm.clicked()
state("command-added")
item = saved().get("ui-command", {})
print("command-added: saved=" + str("ui-command" in saved())
      + " workspace=" + str(item.get("workspace")))

app.add_command_button.clicked()
app.add_name.set_text("Discard me")
app.add_command.set_text("echo discard")
app.add_command_button.clicked()
state("command-closed-filled")
print("command-closed-filled: saved=" + str("discard-me" in saved()))

# Edit and cancel on a saved command still work.
card = None
for child in app.commands_list.get_children():
    labels = [w.get_text() for w in descendants(child) if isinstance(w, Gtk.Label)]
    if "UI command" in labels:
        card = child
        break
edit = next((b for b in buttons(card, []) if b.get_label() == "Edit"), None) if card else None
if edit is not None:
    edit.clicked()
    entries = [w for w in descendants(card) if isinstance(w, Gtk.Entry)]
    cancel = next(b for b in buttons(card, []) if b.get_label() == "Cancel")
    save = next(b for b in buttons(card, []) if b.get_label() == "Save")
    entries[0].set_text("UI command changed")
    cancel.clicked()
    print("edit-cancel: name=" + str(saved().get("ui-command", {}).get("name"))
          + " editor_visible=" + str(entries[0].get_parent().get_visible()))
    edit.clicked()
    entries[0].set_text("UI command edited")
    save.clicked()
    names = [i.get("name") for i in saved().values()]
    print("edit-save: edited=" + str("UI command edited" in names)
          + " old=" + str("UI command" in names))
else:
    print("edit-cancel: missing edit button")
PY
}
# Keep the system data dirs so GTK still finds its icons and pixbuf loaders.
ui_data_dirs=$apps_root/system:/usr/local/share:/usr/share
if [[ -n ${DISPLAY:-} ]] && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  env XDG_DATA_HOME="$apps_root/user" XDG_DATA_DIRS="$ui_data_dirs" XDG_CURRENT_DESKTOP=Hyprland bash -c "$(declare -f ui_253); hypr=$hypr; config=$config; ui_253" > "$work/ui253" 2>"$work/ui253.err"
elif command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a env XDG_DATA_HOME="$apps_root/user" XDG_DATA_DIRS="$ui_data_dirs" XDG_CURRENT_DESKTOP=Hyprland bash -c "$(declare -f ui_253); hypr=$hypr; config=$config; ui_253" > "$work/ui253" 2>"$work/ui253.err"
else
  : > "$work/ui253"
fi
check "ui #253: the top bar only keeps Reset to defaults, and no Add app or Add command buttons remain" \
  'grep -q "^default: header=Reset to defaults plus=2 top_add_labels=0 " "$work/ui253"'
check "ui #253: a + button sits at the bottom of the Startup apps section" \
  'grep -q "^default: app_plus_bottom=True app_plus_label=+ " "$work/ui253"'
check "ui #253: a + button sits at the bottom of the Startup commands section" \
  'grep -q "^default: .* command_plus_bottom=True command_plus_label=+$" "$work/ui253"'
check "ui #253: the search box, app picker, and command form are hidden by default" \
  'grep -q "^default: .* search=False picker=False command_form=False app_add=False command_add=False$" "$work/ui253"'
check "ui #253: + under Startup apps shows the search box, picker, and Add button" \
  'grep -q "^app-open: .* search=True picker=True command_form=False app_add=True " "$work/ui253"'
check "ui #253: the app Add button is across from the workspace selector, and + stays at the bottom" \
  'grep -qx "app-open: add_across=True add_label=Add plus_still_bottom=True" "$work/ui253"'
check "ui #253: selecting an app, activating its row, or Enter in the search does not save it" \
  'grep -qx "app-selected: selected=True saved=False picker_open=True" "$work/ui253"'
check "ui #253: Add saves the picked app on the chosen workspace and closes the picker" \
  'grep -q "^app-added: .* search=False picker=False " "$work/ui253" && grep -qx "app-added: saved=True workspace=4 new=True" "$work/ui253"'
check "ui #253: + under Startup apps opens the picker again and closes it when pressed again" \
  'grep -q "^app-reopen: .* search=True picker=True " "$work/ui253" && grep -q "^app-closed-again: .* search=False picker=False " "$work/ui253"'
check "ui #253: + under Startup commands shows the command form and its Add button" \
  'grep -q "^command-open: .* search=False picker=False command_form=True app_add=False command_add=True$" "$work/ui253"'
check "ui #253: the command Add button is across from the workspace selector, and + stays at the bottom" \
  'grep -qx "command-open: add_across=True add_label=Add plus_still_bottom=True" "$work/ui253"'
check "ui #253: filling the command form does not save it before Add" \
  'grep -qx "command-filled: saved=False" "$work/ui253"'
check "ui #253: Add saves the command on the chosen workspace and hides the form" \
  'grep -q "^command-added: .* command_form=False .* command_add=False$" "$work/ui253" && grep -qx "command-added: saved=True workspace=6" "$work/ui253"'
check "ui #253: + closes a filled command form without saving it" \
  'grep -q "^command-closed-filled: .* command_form=False " "$work/ui253" && grep -qx "command-closed-filled: saved=False" "$work/ui253"'
check "ui #253: Cancel leaves a saved command unchanged and hides its editor" \
  'grep -qx "edit-cancel: name=UI command editor_visible=False" "$work/ui253"'
check "ui #253: Save updates a saved command" \
  'grep -qx "edit-save: edited=True old=False" "$work/ui253"'
# ───────────────────────────────────────────── workspace placement of child-process apps (#242) ──
# Hyprland's exec workspace rule only follows the process it started, so wrapper, splash and
# Electron apps open on the active workspace. apply launches each item on a chosen workspace
# through "startup.sh run-marked <workspace> <nonce> <command>", which sets
# DEMIARCH_STARTUP_PLACE=<workspace>:<nonce> and records the processes it starts, and
# place-windows moves new windows whose process was recorded or carries that marker. Mock hyprctl clients and real processes that carry (or lack) the marker.
export DEMIARCH_STARTUP_PLACE_SECONDS=0
run add "Placement current" "placement-current --flag" current
: > "$MOCK/hyprctl"
run apply
check "placement: items on a chosen workspace launch through run-marked and keep the exec rule" \
  'grep -Eq "run-marked 4 [0-9]+ legacy-cmd.*, \\{ workspace = .4 silent. \}\\)" "$MOCK/hyprctl" && grep -Eq "run-marked 1 [0-9]+ echo.*, \\{ workspace = .1 silent. \}\\)" "$MOCK/hyprctl"'
check "placement: marked items of one apply carry the same nonce" \
  '[[ $(grep -o "run-marked [0-9]* [0-9]*" "$MOCK/hyprctl" | cut -d" " -f3 | sort -u | wc -l) == 1 ]]'
check "placement: an item on the current workspace is launched without a marker" \
  'grep -q "placement-current --flag" "$MOCK/hyprctl" && ! grep "placement-current" "$MOCK/hyprctl" | grep -q DEMIARCH_STARTUP_PLACE'

# Processes standing in for app windows: a Vesktop-like child on workspace 1, a Steam-like child
# on workspace 4, a marked window already on its workspace, a window open before the launch,
# an unmarked window, and a window marked by an earlier apply.
nonce=4242
start_marked() { env "DEMIARCH_STARTUP_PLACE=$1" sleep 60 >/dev/null 2>&1 & echo $!; }
pids=()
vesktop_pid=$(start_marked "1:$nonce"); pids+=("$vesktop_pid")
steam_pid=$(start_marked "4:$nonce"); pids+=("$steam_pid")
placed_pid=$(start_marked "2:$nonce"); pids+=("$placed_pid")
before_pid=$(start_marked "1:$nonce"); pids+=("$before_pid")
stale_pid=$(start_marked "1:1111"); pids+=("$stale_pid")
sleep 60 >/dev/null 2>&1 & plain_pid=$!; pids+=("$plain_pid")

cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
if [[ ${1:-} == clients ]]; then cat "$MOCK/clients"; exit 0; fi
# A window move answers ok and, like Hyprland, puts the window on that workspace in the mock
# clients. While $MOCK/move-fail exists, the move fails instead.
if [[ ${1:-} == dispatch && $* == *hl.dsp.window.move* ]]; then
  if [[ -e $MOCK/move-fail ]]; then echo "error: move failed"; exit 1; fi
  addr=$(sed -n 's/.*address:\(0x[0-9a-fA-F]*\).*/\1/p' <<< "$*")
  ws=$(sed -n 's/.*workspace = "\([0-9]*\)".*/\1/p' <<< "$*")
  if [[ -n $addr && -n $ws && -s $MOCK/clients ]]; then
    jq --arg a "$addr" --argjson w "$ws"       'map(if .address == $a then .workspace = {id: $w, name: ($w | tostring)} else . end)'       "$MOCK/clients" > "$MOCK/clients.new" && mv "$MOCK/clients.new" "$MOCK/clients"
  fi
  echo ok
fi
MOCK
chmod +x "$work/bin/hyprctl"
cat > "$MOCK/clients" <<JSON
[
  {"address": "0xb0", "pid": $before_pid, "workspace": {"id": 3, "name": "3"}},
  {"address": "0xb1", "pid": $vesktop_pid, "workspace": {"id": 3, "name": "3"}},
  {"address": "0xb2", "pid": $steam_pid, "workspace": {"id": 3, "name": "3"}},
  {"address": "0xb3", "pid": $placed_pid, "workspace": {"id": 2, "name": "2"}},
  {"address": "0xb4", "pid": $plain_pid, "workspace": {"id": 3, "name": "3"}},
  {"address": "0xb5", "pid": $stale_pid, "workspace": {"id": 3, "name": "3"}}
]
JSON
: > "$MOCK/hyprctl"
bash "$st" place-windows "$nonce" "0xb0"
moves() { grep '^hyprctl dispatch hl.dsp.window.move' "$MOCK/hyprctl" || true; }
check "placement: a marked child window on the active workspace moves to its workspace, silently" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xb1\", workspace = \"1\", follow = false })"'
check "placement: a second marked app moves to its own workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xb2\", workspace = \"4\", follow = false })"'
check "placement: only those two windows are moved" '[[ $(moves | wc -l) == 2 ]]'
check "placement: a window open before the launch is left alone" '! moves | grep -q 0xb0'
check "placement: a marked window already on its workspace is not moved" '! moves | grep -q 0xb3'
check "placement: an unmarked window is left alone" '! moves | grep -q 0xb4'
check "placement: a window marked by an earlier apply is left alone" '! moves | grep -q 0xb5'

# A new watcher moves a marked window that is off its workspace once, not on every check.
: > "$MOCK/hyprctl"
jq 'map(if .address == "0xb1" then .workspace = {id: 3, name: "3"} else . end)' "$MOCK/clients"   > "$MOCK/clients.new" && mv "$MOCK/clients.new" "$MOCK/clients"
DEMIARCH_STARTUP_PLACE_SECONDS=1 bash "$st" place-windows "$nonce" "0xb0" &
watcher=$!
sleep 0.3
wait "$watcher"
check "placement: a marked window off its workspace is moved once by a new watcher" \
  '[[ $(moves | grep -c 0xb1) == 1 ]]'

: > "$MOCK/hyprctl"
bash "$st" place-windows "not-a-nonce" ""
check "placement: an invalid nonce moves nothing" '[[ -z $(moves) ]]'

: > "$MOCK/hyprctl"
run apply --dry-run
check "placement: a dry run launches nothing and starts no watcher" '[[ ! -s $MOCK/hyprctl ]]'
kill "${pids[@]}" 2>/dev/null || true
wait "${pids[@]}" 2>/dev/null || true

# ───────────────────────────── recorded processes for apps that wipe their environment ──
# Electron apps such as Vesktop rewrite their process title over their own environment, so
# /proc/PID/environ no longer shows DEMIARCH_STARTUP_PLACE. run-marked records the pid and start
# time of each process it starts, and place-windows matches windows against those records.
# These launches run for real (not through the mock), with the marker removed from the app's
# environment to stand in for Electron wiping it.
place_dir_of() { printf '%s/demiarch-startup-place-%s' "$XDG_RUNTIME_DIR" "$1"; }
has_marker() { tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null | grep -q '^DEMIARCH_STARTUP_PLACE='; }
is_recorded() { [[ -r $(place_dir_of "$2")/$1 ]]; }
wait_recorded() { local i; for (( i = 0; i < 50; i++ )); do is_recorded "$1" "$2" && return 0; sleep 0.1; done; return 1; }
# The test PATH has a stub pgrep, so walk /proc directly.
child_pid() {
  local d
  for d in /proc/[0-9]*; do
    [[ $(awk '/^PPid:/ { print $2 }' "$d/status" 2>/dev/null) == "$1" ]] && { printf '%s\n' "${d#/proc/}"; return 0; }
  done
  return 0
}
# named_pid NAME: the pid of the live process whose argv[0] is NAME.
named_pid() {
  local d
  for d in /proc/[0-9]*; do
    [[ $(tr '\0' '\n' < "$d/cmdline" 2>/dev/null | head -1) == "$1" ]] && { printf '%s\n' "${d#/proc/}"; return 0; }
  done
  return 0
}
write_clients() { printf '%s\n' "$1" > "$MOCK/clients"; }

# 1. A child whose environment lacks the marker is still placed from its record.
rn=9101
bash "$st" run-marked 3 "$rn" 'env -u DEMIARCH_STARTUP_PLACE sleep 61' >/dev/null 2>&1 &
launcher1=$!
sleep 0.5
wiped_pid=$(child_pid "$(child_pid "$launcher1")")
wait_recorded "$wiped_pid" "$rn" || true
check "recorded: the launched child has no environment marker, as Vesktop leaves it" \
  '[[ -n $wiped_pid ]] && ! has_marker "$wiped_pid"'
check "recorded: run-marked records the launched child" 'is_recorded "$wiped_pid" "$rn"'
sleep 62 >/dev/null 2>&1 & other_pid=$!
write_clients "[
  {\"address\": \"0xc1\", \"pid\": $wiped_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}},
  {\"address\": \"0xc2\", \"pid\": $other_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}}
]"
: > "$MOCK/hyprctl"
bash "$st" place-windows "$rn" ""
check "recorded: a window whose process lost the marker moves to its assigned workspace, silently" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xc1\", workspace = \"3\", follow = false })"'
check "recorded: an unrelated window is left alone" '! moves | grep -q 0xc2'
check "recorded: the record directory is removed when place-windows exits" '[[ ! -e $(place_dir_of "$rn") ]]'
kill "$wiped_pid" "$other_pid" 2>/dev/null || true
wait "$launcher1" 2>/dev/null || true

# 2. A double-forked descendant whose parents exited is adopted by run-marked (child subreaper).
rn=9102
bash "$st" run-marked 4 "$rn" 'env -u DEMIARCH_STARTUP_PLACE bash -c "( exec -a demiarch-orphan-probe sleep 63 & )"' >/dev/null 2>&1 &
launcher2=$!
sleep 0.8
orphan_pid=$(named_pid 'demiarch-orphan-probe')
wait_recorded "$orphan_pid" "$rn" || true
check "recorded: the double-forked process was orphaned and adopted by run-marked" \
  '[[ -n $orphan_pid ]] && orphan_ppid=$(ps -o ppid= -p "$orphan_pid" | tr -d " ") && [[ $orphan_ppid == "$launcher2" || $orphan_ppid == "$(child_pid "$launcher2")" ]]'
check "recorded: the orphaned descendant has no environment marker" '[[ -n $orphan_pid ]] && ! has_marker "$orphan_pid"'
write_clients "[
  {\"address\": \"0xd1\", \"pid\": $orphan_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}}
]"
: > "$MOCK/hyprctl"
bash "$st" place-windows "$rn" ""
check "recorded: a double-forked orphan's window moves to its assigned workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xd1\", workspace = \"4\", follow = false })"'
kill "$orphan_pid" 2>/dev/null || true
wait "$launcher2" 2>/dev/null || true

# 3. Splash and main window from one launch are both placed; other windows are left alone.
rn=9103
bash "$st" run-marked 2 "$rn" 'env -u DEMIARCH_STARTUP_PLACE bash -c "exec -a demiarch-splash-probe sleep 64 & exec -a demiarch-main-probe sleep 65"' >/dev/null 2>&1 &
launcher3=$!
sleep 0.8
splash_pid=$(named_pid 'demiarch-splash-probe')
main_pid=$(named_pid 'demiarch-main-probe')
wait_recorded "$splash_pid" "$rn" || true
wait_recorded "$main_pid" "$rn" || true
sleep 66 >/dev/null 2>&1 & plain2_pid=$!
sleep 67 >/dev/null 2>&1 & before2_pid=$!
write_clients "[
  {\"address\": \"0xe0\", \"pid\": $before2_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}},
  {\"address\": \"0xe1\", \"pid\": $splash_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}},
  {\"address\": \"0xe2\", \"pid\": $main_pid, \"workspace\": {\"id\": 5, \"name\": \"5\"}},
  {\"address\": \"0xe3\", \"pid\": $plain2_pid, \"workspace\": {\"id\": 1, \"name\": \"1\"}}
]"
: > "$MOCK/hyprctl"
DEMIARCH_STARTUP_PLACE_SECONDS=1 bash "$st" place-windows "$rn" "0xe0"
check "recorded: the splash window of a launch moves to its assigned workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xe1\", workspace = \"2\", follow = false })"'
check "recorded: the main window of the same launch moves to its assigned workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xe2\", workspace = \"2\", follow = false })"'
check "recorded: each of those windows is moved once" '[[ $(moves | wc -l) == 2 ]]'
check "recorded: a window open before the launch is left alone" '! moves | grep -q 0xe0'
check "recorded: an unrelated window is left alone" '! moves | grep -q 0xe3'
check "recorded: the record directory is removed after a multi-window launch" '[[ ! -e $(place_dir_of "$rn") ]]'
kill "$splash_pid" "$main_pid" "$plain2_pid" "$before2_pid" 2>/dev/null || true
wait "$launcher3" 2>/dev/null || true


# ───────────────────────────── class backstop for windows whose pid is not tied to the launch ──
# Hyprland can report pid -1 for an XWayland window whose process it could not resolve (Steam),
# and an app started through D-Bus or a systemd user unit, or one that leaves the launch's
# process tree, has a pid outside run-marked's records. apply records the classes each item on
# a chosen workspace opens (desktop id, StartupWMClass, command program, steam for
# demiarch-steam), and place-windows places a new window by its class or initial class when
# the pid does not match.
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/vesktop.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Vesktop
Exec=vesktop %U
StartupWMClass=vesktop
EOF
cat > "$HOME/.local/share/applications/steam.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Steam
Exec=demiarch-steam %U
EOF
# Saved directly, as Startup apps saves them: add-app only lists installed programs, and
# Vesktop and Steam need not be installed where the tests run.
mkdir -p "$(dirname "$config")"
cat > "$config" <<'EOF'
{"start_workspace": 3, "workspace_count": 5, "items": [
  {"id": "vesktop", "name": "Vesktop", "command": "vesktop", "enabled": true, "workspace": "1", "kind": "app", "desktop": "vesktop.desktop", "wait_on_login": true},
  {"id": "steam", "name": "Steam", "command": "demiarch-steam", "enabled": true, "workspace": "4", "kind": "app", "desktop": "steam.desktop", "wait_on_login": true},
  {"id": "grok-bot", "name": "Grok Bot", "command": "grok-bot", "enabled": true, "workspace": "current", "kind": "app", "desktop": "grok-bot.desktop", "wait_on_login": true}
]}
EOF
: > "$MOCK/hyprctl"
# Keep the watcher alive long enough to read the classes it was given.
DEMIARCH_STARTUP_PLACE_SECONDS=2 bash "$st" apply > "$work/out" 2> "$work/err"
classes_nonce=$(grep -o 'run-marked [0-9]* [0-9]*' "$MOCK/hyprctl" | head -1 | awk '{ print $3 }')
classes_file=$(place_dir_of "${classes_nonce:-none}")/classes
check "class backstop: apply records Vesktop's class on workspace 1 and Steam's on workspace 4" \
  '[[ -r $classes_file ]] && grep -qxP "1\\tvesktop" "$classes_file" && grep -qxP "4\\tsteam" "$classes_file" && grep -qxP "4\\tsteamwebhelper" "$classes_file"'
check "class backstop: an item on the current workspace records no class" \
  '! grep -q "grok-bot" "$classes_file"'
check "class backstop: startup apps launch through run-marked with the Lua exec rule" \
  'grep -Eq "run-marked 1 [0-9]+ vesktop.*, \\{ workspace = .1 silent. \}\\)" "$MOCK/hyprctl" && grep -Eq "run-marked 4 [0-9]+ demiarch-steam.*, \\{ workspace = .4 silent. \}\\)" "$MOCK/hyprctl"'
check "class backstop: no legacy movetoworkspace dispatcher is used to launch" \
  '! grep -q "movetoworkspace" "$MOCK/hyprctl"'
# The watcher apply started runs with the mock hyprctl and removes the directory when done.
for _ in $(seq 1 100); do [[ -e $(place_dir_of "${classes_nonce:-none}") ]] || break; sleep 0.1; done

# A watcher for nonce 9201 with the classes written by hand, as apply writes them. The window
# processes are unrelated to any launch, so only the class can place them.
rn=9201
mkdir -p "$(place_dir_of "$rn")"
printf "1\tvesktop\n4\tsteam\n4\tdemiarch-steam\n4\tsteamwebhelper\n" > "$(place_dir_of "$rn")/classes"
sleep 70 >/dev/null 2>&1 & loose_pid=$!
sleep 71 >/dev/null 2>&1 & loose_before=$!
write_clients "[
  {\"address\": \"0xf0\", \"pid\": $loose_before, \"class\": \"steam\", \"initialClass\": \"steam\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf1\", \"pid\": -1, \"class\": \"steam\", \"initialClass\": \"steam\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf2\", \"pid\": $loose_pid, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf3\", \"pid\": $loose_pid, \"class\": \"Vesktop\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf4\", \"pid\": $loose_pid, \"class\": \"grok-bot\", \"initialClass\": \"grok-bot\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf5\", \"pid\": $loose_pid, \"class\": \"firefox\", \"initialClass\": \"firefox\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf6\", \"pid\": -1, \"class\": \"steam\", \"initialClass\": \"steam\", \"workspace\": {\"id\": 4, \"name\": \"4\"}},
  {\"address\": \"0xf7\", \"pid\": -1, \"class\": \"steamwebhelper\", \"initialClass\": \"steamwebhelper\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xf8\", \"pid\": -1, \"class\": \"Steam\", \"initialClass\": \"Steam\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
bash "$st" place-windows "$rn" "0xf0"
check "class backstop: a Steam window with pid -1 moves to Steam's workspace, silently" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xf1\", workspace = \"4\", follow = false })"'
check "class backstop: a Vesktop window whose pid is outside the launch moves to workspace 1" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xf2\", workspace = \"1\", follow = false })"'
check "class backstop: a window matched by its initial class moves to its workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xf3\", workspace = \"1\", follow = false })"'
check "class backstop: a Steam window open before the launch is left alone" '! moves | grep -q 0xf0'
check "class backstop: Grok Bot and unrelated windows are left alone" \
  '! moves | grep -q 0xf4 && ! moves | grep -q 0xf5'
check "class backstop: a Steam window already on its workspace is not moved" '! moves | grep -q 0xf6'
check "class backstop: a Steam window mapped as steamwebhelper moves to Steam's workspace" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xf7\", workspace = \"4\", follow = false })"'
check "class backstop: class matching ignores case (Steam)" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xf8\", workspace = \"4\", follow = false })"'
check "class backstop: only the five misplaced startup windows are moved" '[[ $(moves | wc -l) == 5 ]]'
check "class backstop: moves use the Hyprland 0.57 Lua dispatcher, not movetoworkspacesilent" \
  '! grep -q movetoworkspace "$MOCK/hyprctl" && [[ $(grep -c "^hyprctl dispatch hl\.dsp\.window\.move" "$MOCK/hyprctl") == 5 ]]'

# Splash then main window: Steam's updater window maps first, then closes, and the main window
# maps later; Vesktop's splash maps, then its main window. Both stages are placed, and a
# window the user opens later is still only moved while the watch runs.
rn=9202
mkdir -p "$(place_dir_of "$rn")"
printf '1\tvesktop\n4\tsteam\n' > "$(place_dir_of "$rn")/classes"
write_clients "[
  {\"address\": \"0xa1\", \"pid\": -1, \"class\": \"steam\", \"initialClass\": \"steam\", \"title\": \"Steam - Updating\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xa2\", \"pid\": $loose_pid, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"title\": \"Vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
DEMIARCH_STARTUP_PLACE_SECONDS=3 bash "$st" place-windows "$rn" "" &
watcher=$!
sleep 1
write_clients "[
  {\"address\": \"0xa3\", \"pid\": -1, \"class\": \"steam\", \"initialClass\": \"steam\", \"title\": \"Steam\", \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0xa4\", \"pid\": $loose_pid, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"title\": \"Discord\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
wait "$watcher"
check "splash: Steam's updater window moves to workspace 4" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xa1\", workspace = \"4\", follow = false })"'
check "splash: Steam's main window, mapped after the updater closed, moves to workspace 4" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xa3\", workspace = \"4\", follow = false })"'
check "splash: Vesktop's splash window moves to workspace 1" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xa2\", workspace = \"1\", follow = false })"'
check "splash: Vesktop's main window, mapped after the splash, moves to workspace 1" \
  'moves | grep -qF "hl.dsp.window.move({ window = \"address:0xa4\", workspace = \"1\", follow = false })"'
check "splash: each splash and main window is moved once" '[[ $(moves | wc -l) == 4 ]]'
check "splash: the record directory is removed when the watch ends" '[[ ! -e $(place_dir_of "$rn") ]]'

# After the watch ends, a window of the same app opened later is not moved.
rn=9203
write_clients "[
  {\"address\": \"0xa5\", \"pid\": -1, \"class\": \"steam\", \"initialClass\": \"steam\", \"workspace\": {\"id\": 2, \"name\": \"2\"}}
]"
: > "$MOCK/hyprctl"
bash "$st" place-windows "$rn" ""
check "class backstop: with no records left, a later Steam window is not moved" '[[ -z $(moves) ]]'
kill "$loose_pid" "$loose_before" 2>/dev/null || true
wait "$loose_pid" "$loose_before" 2>/dev/null || true

# ───────────────────────────── keeping startup windows on their workspace until they settle ──
# A window is not done after one move. Until it has stayed on its workspace for
# DEMIARCH_STARTUP_SETTLE_SECONDS (default 8) after first landing there, place-windows moves it
# back whenever it is seen elsewhere, so an app that pulls its window back to the active
# workspace while it starts (Vesktop shows its main window after its splash closes) still ends
# on its workspace. After that it is settled, and a move by the user sticks. Unmapped windows
# wait until they map, and a failed move is logged and tried again.
set_ws() {
  jq --arg a "$1" --argjson w "$2" \
    'map(if .address == $a then .workspace = {id: $w, name: ($w | tostring)} else . end)' \
    "$MOCK/clients" > "$MOCK/clients.new" && mv "$MOCK/clients.new" "$MOCK/clients"
}
ws_of() { jq -r --arg a "$1" '.[] | select(.address == $a) | .workspace.id' "$MOCK/clients"; }
place_log=$XDG_STATE_HOME/demiarch/startup-place.log
sleep 80 >/dev/null 2>&1 & settle_pid=$!

# Vesktop's main window lands on workspace 1, then is pulled back to the active workspace 3
# while it starts.
rn=9301
mkdir -p "$(place_dir_of "$rn")"
printf "1\tvesktop\n" > "$(place_dir_of "$rn")/classes"
write_clients "[
  {\"address\": \"0x91\", \"pid\": -1, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
DEMIARCH_STARTUP_PLACE_SECONDS=6 DEMIARCH_STARTUP_SETTLE_SECONDS=4 bash "$st" place-windows "$rn" "" &
watcher=$!
sleep 1
landed_first=$(ws_of 0x91)
set_ws 0x91 3
sleep 1.5
wait "$watcher"
check "settle: Vesktop's window is moved to workspace 1" '[[ $landed_first == 1 ]]'
check "settle: Vesktop pulled back to workspace 3 before it settled is moved back to workspace 1" \
  '[[ $(ws_of 0x91) == 1 ]] && [[ $(moves | grep -c 0x91) == 2 ]]'

# A move that fails is logged and tried again until the window lands.
rn=9302
mkdir -p "$(place_dir_of "$rn")"
printf "1\tvesktop\n" > "$(place_dir_of "$rn")/classes"
write_clients "[
  {\"address\": \"0x92\", \"pid\": -1, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
rm -f "$place_log"
: > "$MOCK/move-fail"
DEMIARCH_STARTUP_PLACE_SECONDS=5 DEMIARCH_STARTUP_SETTLE_SECONDS=1 bash "$st" place-windows "$rn" "" &
watcher=$!
sleep 1.5
rm -f "$MOCK/move-fail"
wait "$watcher"
check "failed move: a failed move is logged to startup-place.log" \
  '[[ -s $place_log ]] && grep -q "move of 0x92 to workspace 1 failed (exit 1): error: move failed" "$place_log"'
check "failed move: the move is tried again until the window lands on workspace 1" \
  '[[ $(ws_of 0x92) == 1 ]] && [[ $(moves | grep -c 0x92) -ge 2 ]]'

# Once a window has settled on its workspace, a move by the user is respected.
rn=9303
mkdir -p "$(place_dir_of "$rn")"
printf "1\tvesktop\n" > "$(place_dir_of "$rn")/classes"
write_clients "[
  {\"address\": \"0x93\", \"pid\": -1, \"class\": \"vesktop\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
DEMIARCH_STARTUP_PLACE_SECONDS=6 DEMIARCH_STARTUP_SETTLE_SECONDS=1 bash "$st" place-windows "$rn" "" &
watcher=$!
sleep 3
settled_ws=$(ws_of 0x93)
set_ws 0x93 3
sleep 1.5
wait "$watcher"
check "settled: the window is on workspace 1 before the user moves it" '[[ $settled_ws == 1 ]]'
check "settled: a window the user moves after it settled is not dragged back" \
  '[[ $(ws_of 0x93) == 3 ]] && [[ $(moves | grep -c 0x93) == 1 ]]'

# An unmapped window is left until it maps. Its class and initial class are empty, and its pid
# is recorded, so it is placed by its process.
rn=9304
bash "$st" run-marked 1 "$rn" 'env -u DEMIARCH_STARTUP_PLACE sleep 81' >/dev/null 2>&1 &
launcher4=$!
sleep 0.5
unmapped_pid=$(child_pid "$(child_pid "$launcher4")")
wait_recorded "$unmapped_pid" "$rn" || true
printf "1\tvesktop\n" > "$(place_dir_of "$rn")/classes"
write_clients "[
  {\"address\": \"0x94\", \"pid\": ${unmapped_pid:-0}, \"class\": \"\", \"initialClass\": \"\", \"mapped\": false, \"workspace\": {\"id\": 3, \"name\": \"3\"}},
  {\"address\": \"0x95\", \"pid\": $settle_pid, \"class\": \"\", \"initialClass\": \"vesktop\", \"workspace\": {\"id\": 3, \"name\": \"3\"}}
]"
: > "$MOCK/hyprctl"
DEMIARCH_STARTUP_PLACE_SECONDS=5 DEMIARCH_STARTUP_SETTLE_SECONDS=1 bash "$st" place-windows "$rn" "" &
watcher=$!
sleep 1.2
unmapped_moves=$(moves | grep -c 0x94)
jq 'map(if .address == "0x94" then .mapped = true else . end)' "$MOCK/clients" > "$MOCK/clients.new" \
  && mv "$MOCK/clients.new" "$MOCK/clients"
wait "$watcher"
check "unmapped: a window reported as unmapped is not moved while it is unmapped" '[[ $unmapped_moves == 0 ]]'
check "unmapped: the window is placed by its recorded process once it maps, with empty class fields" \
  '[[ $(ws_of 0x94) == 1 ]]'
check "empty fields: a window with an empty class is placed by its initial class" '[[ $(ws_of 0x95) == 1 ]]'
kill "$unmapped_pid" "$settle_pid" 2>/dev/null || true
wait "$launcher4" "$settle_pid" 2>/dev/null || true

# ───────────────────────────────────────── login theme readiness before startup apps (#243) ──
# apply --login waits until the systemd user environment has WAYLAND_DISPLAY, gsettings
# color-scheme is prefer-dark, and the desktop portal reports prefer dark, then launches.
# Mock systemctl, gsettings and busctl; each becomes ready when its file exists.
mkdir -p "$work/gate-bin"
cat > "$work/gate-bin/systemctl" <<'MOCK'
#!/usr/bin/env bash
printf 'systemctl %s\n' "$*" >> "$MOCK/gate-calls"
[[ -e $MOCK/env-ready ]] || { echo "Failed to connect to user scope bus" >&2; exit 1; }
printf 'HOME=/home/test\nWAYLAND_DISPLAY=wayland-1\n'
MOCK
cat > "$work/gate-bin/gsettings" <<'MOCK'
#!/usr/bin/env bash
printf 'gsettings %s\n' "$*" >> "$MOCK/gate-calls"
if [[ -e $MOCK/theme-ready ]]; then echo "'prefer-dark'"; else echo "'default'"; fi
MOCK
cat > "$work/gate-bin/busctl" <<'MOCK'
#!/usr/bin/env bash
printf 'busctl %s\n' "$*" >> "$MOCK/gate-calls"
[[ -e $MOCK/portal-ready ]] || { echo "Call failed: not provided" >&2; exit 1; }
if [[ -e $MOCK/portal-light ]]; then echo "v v u 2"; else echo "v v u 1"; fi
MOCK
chmod +x "$work/gate-bin/"*
gate_path=$work/gate-bin:$work/bin:$PATH
gate_run() { PATH=$gate_path bash "$st" "$@" > "$work/out" 2> "$work/err"; }
ms_since() { echo $(( ($(date +%s%N) - $1) / 1000000 )); }

# The placement tests left their own items; start from two enabled items again.
rm -f "$config"
run add Firefox firefox 5
run add Terminal "ghostty -e btop" current

rm -f "$MOCK/env-ready" "$MOCK/theme-ready" "$MOCK/portal-ready" "$MOCK/portal-light"
: > "$MOCK/gate-calls"
: > "$MOCK/hyprctl"
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=1 gate_run apply --login
elapsed=$(ms_since "$start")
check "login gate: nothing ready, apply --login still launches after the timeout (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && grep -q "ghostty -e btop" "$MOCK/hyprctl" && (( elapsed >= 900 && elapsed < 4000 ))'
check "login gate: the wait checks the user environment (#243)" \
  'grep -q "^systemctl --user show-environment" "$MOCK/gate-calls"'

: > "$MOCK/env-ready"; : > "$MOCK/theme-ready"; : > "$MOCK/portal-ready"
: > "$MOCK/gate-calls"
: > "$MOCK/hyprctl"
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=5 gate_run apply --login
elapsed=$(ms_since "$start")
check "login gate: all ready, apply --login launches without waiting (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && (( elapsed < 900 ))'
check "login gate: once ready, the dark theme and the portal appearance were read (#243)" \
  'grep -q "^gsettings get org.gnome.desktop.interface color-scheme" "$MOCK/gate-calls" && grep -q "^busctl --user call org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop org.freedesktop.portal.Settings Read ss org.freedesktop.appearance color-scheme" "$MOCK/gate-calls"'

# Ready later: the portal reports light until it is switched to dark after about 0.6 s.
: > "$MOCK/portal-light"
: > "$MOCK/hyprctl"
( sleep 0.6; rm -f "$MOCK/portal-light" ) &
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=5 gate_run apply --login
elapsed=$(ms_since "$start")
wait
check "login gate: apply --login waits while the portal still reports light, then launches (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && (( elapsed >= 500 && elapsed < 4000 ))'

# The dark theme not set yet holds the launch too.
rm -f "$MOCK/theme-ready"
: > "$MOCK/hyprctl"
( sleep 0.6; : > "$MOCK/theme-ready" ) &
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=5 gate_run apply --login
elapsed=$(ms_since "$start")
wait
check "login gate: apply --login waits until gsettings color-scheme is prefer-dark (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && (( elapsed >= 500 && elapsed < 4000 ))'

# The imported environment not there yet holds the launch too.
rm -f "$MOCK/env-ready"
: > "$MOCK/hyprctl"
( sleep 0.6; : > "$MOCK/env-ready" ) &
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=5 gate_run apply --login
elapsed=$(ms_since "$start")
wait
check "login gate: apply --login waits until the user environment has WAYLAND_DISPLAY (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && (( elapsed >= 500 && elapsed < 4000 ))'

# apply without --login, and a dry run, never wait.
rm -f "$MOCK/env-ready" "$MOCK/theme-ready" "$MOCK/portal-ready"
: > "$MOCK/hyprctl"
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=3 gate_run apply
elapsed=$(ms_since "$start")
check "login gate: apply without --login does not wait (#243)" \
  'grep -q "firefox" "$MOCK/hyprctl" && (( elapsed < 900 ))'
: > "$MOCK/hyprctl"
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=3 gate_run apply --dry-run --login
elapsed=$(ms_since "$start")
check "login gate: a dry run does not wait and launches nothing (#243)" \
  '! grep -q "exec_cmd" "$MOCK/hyprctl" && (( elapsed < 900 ))'

# Nothing enabled: no wait.
run disable firefox
run disable terminal
start=$(date +%s%N)
DEMIARCH_STARTUP_READY_TIMEOUT=3 gate_run apply --login
elapsed=$(ms_since "$start")
check "login gate: apply --login with nothing enabled does not wait (#243)" '(( elapsed < 900 ))'
run enable firefox
run enable terminal

# ────────────────────────────────────────── per-app wait-on-login toggle ──
apps_env add-app da205-music 2 >/dev/null 2>&1 || true
check "wait-on-login: add-app defaults wait_on_login to true" \
  'jq -e ".items[] | select(.kind == \"app\" and .desktop == \"da205-music.desktop\") | .wait_on_login == true" "$config" >/dev/null'

# Legacy app entry missing wait_on_login defaults to true in items and --dump.
jq '.items += [{"id":"legacy-app","name":"Legacy App","command":"legacy-app-bin","enabled":true,"workspace":"3","kind":"app","desktop":"legacy-app.desktop"}]' "$config" > "$config.tmp" && mv "$config.tmp" "$config"
run items
check "wait-on-login: legacy app without wait_on_login defaults to true in items" \
  'jq -e ".[] | select(.id == \"legacy-app\") | .wait_on_login == true" <<< "$(out)" >/dev/null'
python3 "$hypr/startup-settings.py" --dump > "$work/wait-dump"
check "wait-on-login: legacy app without wait_on_login defaults to true in --dump" \
  'jq -e ".items[] | select(.id == \"legacy-app\") | .wait_on_login == true" "$work/wait-dump" >/dev/null'

run wait-on-login legacy-app off
check "wait-on-login: turning off persists false and records last action" \
  'jq -e ".items[] | select(.id == \"legacy-app\") | .wait_on_login == false" "$config" >/dev/null && run last && [[ $(out) == "wait-on-login legacy-app off" ]]'
run wait-on-login legacy-app on
check "wait-on-login: turning on persists true and records last action" \
  'jq -e ".items[] | select(.id == \"legacy-app\") | .wait_on_login == true" "$config" >/dev/null && run last && [[ $(out) == "wait-on-login legacy-app on" ]]'

run wait-on-login firefox off; rc=$?
check "wait-on-login: rejects startup commands" \
  '[[ $rc == 1 ]] && err | grep -q "only startup apps"'
run wait-on-login legacy-app maybe; rc=$?
check "wait-on-login: rejects invalid values" \
  '[[ $rc == 1 ]] && err | grep -q "must be on or off"'

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a python3 - "$hypr" "$config" <<'PY' > "$work/wait-ui.out" 2>"$work/wait-ui.err"
import importlib.util, json, sys
hypr, cfg = sys.argv[1], sys.argv[2]
sys.path.insert(0, hypr)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
spec = importlib.util.spec_from_file_location("startup_settings", hypr + "/startup-settings.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
dg.init()
win = ss.StartupSettings(dg, Gtk)

def walk(w):
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from walk(c)

def switches_in(card):
    return [w for w in walk(card) if isinstance(w, Gtk.Switch)]

def labels_in(card):
    return [w.get_text() for w in walk(card) if isinstance(w, Gtk.Label)]

app_cards = win.apps_list.get_children()
cmd_cards = win.commands_list.get_children()
assert any("Wait on login" in labels_in(c) for c in app_cards), "missing Wait on login label on app card"
assert all("Wait on login" not in labels_in(c) for c in cmd_cards), "command card should not have Wait on login"

# Toggle wait_on_login off via StartupSettings handler and verify persistence
win.on_wait_on_login(None, False, "legacy-app")
with open(cfg, encoding="utf-8") as fh:
    items = {i["id"]: i for i in json.load(fh)["items"]}
assert items["legacy-app"]["wait_on_login"] is False, "wait_on_login did not persist false"

# Disabled app card should have its Wait on login switch insensitive
win.on_enabled(None, False, "legacy-app")
for c in win.apps_list.get_children():
    if "Legacy App" in labels_in(c):
        sw = switches_in(c)
        assert len(sw) == 2 and sw[1].get_sensitive() is False, "disabled app wait switch should be insensitive"
print("ok")
PY
  wait_ui_rc=$?
  check "wait-on-login UI: app cards have Wait on login toggle, command cards omit it, and toggling persists" \
    '[[ $wait_ui_rc == 0 ]] && grep -qx ok "$work/wait-ui.out" && ! grep -qE "Gtk-CRITICAL|Gdk-CRITICAL|Traceback" "$work/wait-ui.err"'
fi


# Startup app cards list "Wait on login" above the "Open on" / "Remove" row, so the wait
# toggle at the bottom of one card is not next to the enable toggle of the next card.
if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a python3 - "$hypr" <<'PY' > "$work/row-order.out" 2>"$work/row-order.err"
import importlib.util, sys
hypr = sys.argv[1]
sys.path.insert(0, hypr)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
spec = importlib.util.spec_from_file_location("startup_settings", hypr + "/startup-settings.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
dg.init()
win = ss.StartupSettings(dg, Gtk)

def walk(w):
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from walk(c)

def row_index(card, pred):
    for i, child in enumerate(card.get_children()):
        if any(pred(w) for w in walk(child)):
            return i
    return None

def is_label(text):
    return lambda w: isinstance(w, Gtk.Label) and w.get_text() == text

def is_button(text):
    return lambda w: isinstance(w, Gtk.Button) and w.get_label() == text

app_cards = [c for c in win.apps_list.get_children()
             if c.get_style_context().has_class("demiarch-card")]
assert len(app_cards) >= 2, f"expected several app cards, got {len(app_cards)}"
for card in app_cards:
    kids = card.get_children()
    head = row_index(card, lambda w: isinstance(w, Gtk.Switch))
    wait = row_index(card, is_label("Wait on login"))
    open_on = row_index(card, is_label("Open on"))
    remove = row_index(card, is_button("Remove"))
    assert None not in (head, wait, open_on, remove), (head, wait, open_on, remove)
    assert head < wait, f"enable toggle row {head} should be above Wait on login row {wait}"
    assert wait < open_on, f"Wait on login row {wait} should be above Open on row {open_on}"
    assert open_on == remove, "Open on and Remove should share one row"
    assert open_on == len(kids) - 1, "Open on / Remove should be the last row of an app card"

for card in win.commands_list.get_children():
    if not card.get_style_context().has_class("demiarch-card"):
        continue
    assert row_index(card, is_label("Wait on login")) is None, "command card gained Wait on login"
    open_on = row_index(card, is_label("Open on"))
    assert open_on == 1, f"command card Open on row moved to {open_on}"
print("ok", len(app_cards))
PY
  row_order_rc=$?
  check "card row order: app cards put Wait on login above the Open on / Remove row" \
    '[[ $row_order_rc == 0 ]] && grep -q "^ok " "$work/row-order.out" && ! grep -qE "Gtk-CRITICAL|Gdk-CRITICAL|Traceback" "$work/row-order.err"'
fi
# demiArch #353: the + add cards in Startup apps and Startup commands span the full width
# of their section, matching the startup item cards, with the + centered inside.
if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  xvfb-run -a python3 - "$hypr" <<'PY' > "$work/plus-width.out" 2> "$work/plus-width.err"
import importlib.util, sys
hypr = sys.argv[1]
sys.path.insert(0, hypr)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
spec = importlib.util.spec_from_file_location("startup_settings", hypr + "/startup-settings.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
dg.init()
app = ss.StartupSettings(dg, Gtk)
app.win.show_all()
for _ in range(20):
    while Gtk.events_pending():
        Gtk.main_iteration()

def item_cards(lst):
    return [c for c in lst.get_children() if c.get_style_context().has_class("demiarch-card")]

for section, button, lst in (("apps", app.add_app_button, app.apps_list),
                            ("commands", app.add_command_button, app.commands_list)):
    alloc = button.get_allocation()
    cards = item_cards(lst)
    label = button.get_child()
    la = label.get_allocation()
    full = (button.get_halign() == Gtk.Align.FILL and button.get_hexpand()
            and alloc.width == lst.get_allocation().width
            and all(c.get_allocation().width == alloc.width for c in cards)
            and alloc.width > button.get_preferred_width()[0] * 2)
    centered = (isinstance(label, Gtk.Label) and label.get_text() == "+"
                and label.get_halign() == Gtk.Align.CENTER
                and abs((la.x + la.width / 2) - (alloc.x + alloc.width / 2)) <= 1)
    print(f"{section}: full_width={full} centered={centered} button_w={alloc.width}"
          f" list_w={lst.get_allocation().width} item_cards={len(cards)}")
PY
  plus_width_rc=$?
  check "ui #353: the + add card under Startup apps spans the full card width" \
    '[[ $plus_width_rc == 0 ]] && grep -q "^apps: full_width=True " "$work/plus-width.out"'
  check "ui #353: the + under Startup apps is centered inside its card" \
    'grep -q "^apps: full_width=[A-Za-z]* centered=True " "$work/plus-width.out"'
  check "ui #353: the + add card under Startup commands spans the full card width" \
    'grep -q "^commands: full_width=True " "$work/plus-width.out"'
  check "ui #353: the + under Startup commands is centered inside its card" \
    'grep -q "^commands: full_width=[A-Za-z]* centered=True " "$work/plus-width.out"'
  check "ui #353: the + add card checks raise no GTK errors" \
    '! grep -qE "Gtk-CRITICAL|Gdk-CRITICAL|Traceback" "$work/plus-width.err"'
fi

echo
# ───────────────────────────── subreaper reaps orphaned descendants while the command runs (#532) ──
# A double-forked descendant is reparented to run-marked. When it exits while the launched
# command is still running, run-marked has to reap it then, not only after the command exits.
rn=9532
zombie_probe=$work/zombie-probe.py
cat > "$zombie_probe" <<'PY'
import os, sys, time
pid = os.fork()
if pid == 0:
    if os.fork() == 0:
        with open(sys.argv[1], "w") as f:
            f.write(str(os.getpid()))
        time.sleep(0.5)
        os._exit(0)
    os._exit(0)
time.sleep(float(sys.argv[2]))
PY
rm -f "$work/orphan.pid"
bash "$st" run-marked 3 "$rn" "python3 '$zombie_probe' '$work/orphan.pid' 6" >/dev/null 2>&1 &
launcher_z=$!
for _ in $(seq 50); do [[ -s $work/orphan.pid ]] && break; sleep 0.1; done
orphan_z=$(cat "$work/orphan.pid" 2>/dev/null)
sleep 1.5
subreaper_z=$(child_pid "$launcher_z")
proc_state() { sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | awk '{print $1}'; }
command_running() {
  local cmd
  [[ -n $subreaper_z ]] || return 1
  cmd=$(child_pid "$subreaper_z")
  [[ -n $cmd ]] && [[ $(proc_state "$cmd") != Z ]]
}
check "subreaper: the launched command is still running after its orphaned descendant exited" command_running
orphan_reaped() {
  [[ -n $orphan_z ]] || return 1
  [[ ! -e /proc/$orphan_z ]] && return 0
  [[ $(proc_state "$orphan_z") != Z ]]
}
check "subreaper: an orphaned descendant that exits is reaped while the command still runs" orphan_reaped
no_defunct_child() {
  [[ -n $subreaper_z ]] && ! ps -o stat= --ppid "$subreaper_z" | grep -q Z
}
check "subreaper: no <defunct> child is left under run-marked while the command runs" no_defunct_child
wait "$launcher_z" 2>/dev/null
z_status=$?
check "subreaper: run-marked exits 0 when the command exits 0" '[[ $z_status == 0 ]]'

bash "$st" run-marked 3 9533 'exit 7' >/dev/null 2>&1
seven=$?
check "subreaper: run-marked keeps the command's exit code 7" '[[ $seven == 7 ]]'
bash "$st" run-marked 3 9534 'kill -9 $$' >/dev/null 2>&1
killed=$?
check "subreaper: run-marked reports 128+9 when the command is killed by SIGKILL" '[[ $killed == 137 ]]'

# Signals sent to run-marked reach the command, and the exit code is 128 + signal. Reset
# signal dispositions to SIG_DFL: a background job inherits SIGINT/SIGQUIT ignored, and a
# non-interactive test runner (e.g. under nohup) may also inherit SIGHUP ignored.
sig_reset=$work/sig-reset.py
cat > "$sig_reset" <<'PY'
import os, signal, sys
for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGHUP, signal.SIGTERM):
    signal.signal(s, signal.SIG_DFL)
os.execv("/bin/bash", ["bash"] + sys.argv[1:])
PY
for spec in TERM:143 INT:130 HUP:129; do
  sig=${spec%%:*} want=${spec##*:}
  rm -rf "$(place_dir_of 9535)"
  python3 "$sig_reset" "$st" run-marked 3 9535 'sleep 45' >/dev/null 2>&1 &
  launcher_s=$!
  sub_s='' cmd_s=''
  for _ in $(seq 50); do
    sub_s=$(child_pid "$launcher_s")
    [[ -n $sub_s ]] && cmd_s=$(child_pid "$sub_s")
    [[ -n $cmd_s && -f $(place_dir_of 9535)/$cmd_s ]] && break
    sleep 0.1
  done
  kill -"$sig" "$sub_s" 2>/dev/null
  forwarded() {
    [[ -n $cmd_s ]] || return 1
    for _ in $(seq 50); do
      [[ ! -e /proc/$cmd_s || $(proc_state "$cmd_s") == Z ]] && return 0
      sleep 0.1
    done
    return 1
  }
  check "subreaper: SIG$sig sent to run-marked is forwarded to the command" forwarded
  wait "$launcher_s" 2>/dev/null
  got=$?
  check "subreaper: run-marked exits $want after SIG$sig" '[[ $got == "$want" ]]'
  [[ -n $cmd_s ]] && kill "$cmd_s" 2>/dev/null
done

echo "$passed passed, $failed failed"
(( failed == 0 ))
