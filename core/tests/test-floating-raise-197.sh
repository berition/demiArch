#!/usr/bin/env bash
# Floating mode: Super+H/J/K/L raises the newly focused window to the top (#197).
# Loads mode-common.lua under a stubbed hl table and presses the focus keys.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# probe MODE KEY [nowindow]
# Prints one line per dispatch made by that key, in order.
probe() {
  local mode=$1 key=$2 nowindow=${3:-}
  local lua_home=$work/lua-$mode
  mkdir -p "$lua_home/.config/hypr" "$lua_home/.local/state/demiarch"
  cp "$hypr"/*.lua "$lua_home/.config/hypr/"
  cp "$repo/desktops/$mode/mode.lua" "$lua_home/.config/hypr/mode.lua"
  printf '%s\n' "$mode" > "$lua_home/.local/state/demiarch/desktop-mode"
  cat > "$lua_home/probe.lua" <<'LUA'
local binds = {}
local dispatched = {}
local active = { at = { x = 100, y = 200 }, size = { x = 400, y = 300 } }
local no_window = os.getenv("PROBE_NO_WINDOW") == "1"

local function describe(d)
  if type(d) ~= "table" then return tostring(d) end
  local a = d.args and d.args[1]
  local extra = ""
  if type(a) == "table" then
    if a.direction then extra = " direction=" .. tostring(a.direction) end
    if a.mode then extra = extra .. " mode=" .. tostring(a.mode) end
    if a.x then extra = extra .. " x=" .. tostring(a.x) .. " y=" .. tostring(a.y) end
  elseif a ~= nil then
    extra = " " .. tostring(a)
  end
  return tostring(d.call) .. extra
end

local function stub(name)
  return setmetatable({}, {
    __index = function(_, k) return stub(name .. "." .. k) end,
    __call = function(_, ...) return { call = name, args = { ... } } end,
  })
end

hl = setmetatable({}, {
  __index = function(_, k)
    if k == "bind" then
      return function(key, action) binds[key] = action end
    elseif k == "dispatch" then
      return function(d) table.insert(dispatched, describe(d)) end
    elseif k == "get_active_window" then
      return function()
        if no_window then return nil end
        return active
      end
    elseif k == "get_config" then
      return function() return nil end
    elseif k == "on" then
      return function() end
    end
    return stub("hl." .. k)
  end,
})

local lua_home = ...
local key = select(2, ...)
package.path = lua_home .. "/.config/hypr/?.lua;" .. package.path
require("mode")
local action = binds[key]
if action == nil then
  print("unbound")
  return
end
if type(action) == "function" then
  action()
else
  table.insert(dispatched, describe(action))
end
for _, line in ipairs(dispatched) do print(line) end
LUA
  HOME=$lua_home XDG_STATE_HOME=$lua_home/.local/state PROBE_NO_WINDOW=${nowindow:+1} \
    lua "$lua_home/probe.lua" "$lua_home" "$key"
}

floating_raises() {
  local key=$1 dir=$2 out
  out=$(probe floating "$key") || return 1
  grep -qx "hl.dsp.focus direction=$dir" <<< "$out" || return 1
  grep -qx "hl.dsp.window.alter_zorder mode=top" <<< "$out" || return 1
  grep -q '^hl.dsp.cursor.move ' <<< "$out" || return 1
  # Order: focus, then raise, then warp.
  [[ $(sed -n '1p' <<< "$out") == "hl.dsp.focus direction=$dir" ]] || return 1
  [[ $(sed -n '2p' <<< "$out") == "hl.dsp.window.alter_zorder mode=top" ]] || return 1
  [[ $(sed -n '3p' <<< "$out") == hl.dsp.cursor.move* ]] || return 1
  [[ $(wc -l <<< "$out") -eq 3 ]]
}

check "Floating Super+H focuses left, raises the window, then warps (#197)" floating_raises "SUPER + H" l
check "Floating Super+J focuses down, raises the window, then warps (#197)" floating_raises "SUPER + J" d
check "Floating Super+K focuses up, raises the window, then warps (#197)" floating_raises "SUPER + K" u
check "Floating Super+L focuses right, raises the window, then warps (#197)" floating_raises "SUPER + L" r

no_window_does_not_raise() {
  local out
  out=$(probe floating "SUPER + H" nowindow) || return 1
  grep -qx "hl.dsp.focus direction=l" <<< "$out" || return 1
  ! grep -q alter_zorder <<< "$out" && ! grep -q cursor.move <<< "$out"
}
check "Floating Super+H with no active window focuses and does not raise (#197)" no_window_does_not_raise

tiling_also_raises() {
  local key=$1 dir=$2 out
  out=$(probe tiling "$key") || return 1
  [[ $(sed -n '1p' <<< "$out") == "hl.dsp.focus direction=$dir" ]] || return 1
  [[ $(sed -n '2p' <<< "$out") == "hl.dsp.window.alter_zorder mode=top" ]] || return 1
  [[ $(sed -n '3p' <<< "$out") == hl.dsp.cursor.move* ]] || return 1
  [[ $(wc -l <<< "$out") -eq 3 ]]
}

check "Tiling Super+H shares unified focus, raise and warp (#197, #172)" tiling_also_raises "SUPER + H" l
check "Tiling Super+J shares unified focus, raise and warp (#197, #172)" tiling_also_raises "SUPER + J" d
check "Tiling Super+K shares unified focus, raise and warp (#197, #172)" tiling_also_raises "SUPER + K" u
check "Tiling Super+L shares unified focus, raise and warp (#197, #172)" tiling_also_raises "SUPER + L" r

alt_tab_still_raises() {
  local out
  out=$(probe floating "ALT + Tab") || return 1
  grep -q cycle_next <<< "$out" && grep -qx "hl.dsp.window.alter_zorder mode=top" <<< "$out"
}
check "Floating Alt+Tab still cycles and raises (#197)" alt_tab_still_raises

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
