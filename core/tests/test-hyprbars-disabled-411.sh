#!/usr/bin/env bash
# Regression tests for #411: with Title bars set to Floating only, hyprbars still drew title
# bars in Tiling mode (outside the window border), on new windows as well as open ones.
# When title bars are off for the active mode, mode-common.lua now adds a catch-all
# hyprbars:no_bar rule (match class .*), besides plugin.hyprbars.enabled = false.
# Loads mode-common.lua under a stubbed hl for all 4 title bar settings x both desktop modes,
# including a mode switch and a settings change followed by a reload.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
common=$repo/desktops/shared/hypr/mode-common.lua

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# eval_common MODE SETTING [PLUGIN_LOADED=1]: print the hyprbars config and window rules.
eval_common() {
  local mode=$1 setting=$2 plugin=${3:-1} home=$work/home
  rm -rf "$home"
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf '%s\n' "$mode" > "$home/.local/state/demiarch/desktop-mode"
  [[ $setting == UNSET ]] || printf '%s\n' "$setting" > "$home/.config/demiarch/hyprbars"
  HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config \
    PLUGIN_LOADED=$plugin lua - "$common" <<'LUA'
local common = arg[1]
local plugin_loaded = os.getenv("PLUGIN_LOADED") == "1"
local cfg = {}
local rules = {}
local buttons = 0

hl = {
  dsp = {
    focus = function() return "focus" end,
    exec_cmd = function(cmd) return "exec:" .. tostring(cmd) end,
    layout = function(op) return "layout:" .. tostring(op) end,
    cursor = { move = function() return "cursor.move" end },
    window = {
      cycle_next = function() return "cycle_next" end,
      alter_zorder = function() return "alter_zorder" end,
      fullscreen = function() return "fullscreen" end,
      float = function() return "float" end,
      swap = function() return "swap" end,
      move = function() return "move" end,
      resize = function() return "resize" end,
      drag = function() return "drag" end,
    },
  },
  plugin = { hyprbars = { add_button = function() buttons = buttons + 1 end } },
  workspace_rule = function() end,
  window_rule = function(r)
    local parts = { "name=" .. tostring(r.name) }
    if type(r.match) == "table" then
      local m = {}
      for k, v in pairs(r.match) do m[#m + 1] = tostring(k) .. "=" .. tostring(v) end
      table.sort(m)
      parts[#parts + 1] = "match:" .. table.concat(m, ";")
    end
    for k, v in pairs(r) do
      if k ~= "name" and k ~= "match" then parts[#parts + 1] = tostring(k) .. "=" .. tostring(v) end
    end
    rules[#rules + 1] = table.concat(parts, " ")
  end,
  config = function(c)
    local h = c.plugin and c.plugin.hyprbars
    if type(h) == "table" then
      for k, v in pairs(h) do
        if type(v) ~= "table" then cfg[k] = tostring(v) end
      end
      if type(h.col) == "table" then cfg["col.text"] = tostring(h.col.text) end
    end
  end,
  get_config = function(k)
    if plugin_loaded and k == "plugin.hyprbars.bar_height" then return 15 end
    return nil
  end,
  on = function() end,
  bind = function() end,
  dispatch = function() end,
  exec_cmd = function() end,
  get_active_window = function() return nil end,
}

dofile(common)

local keys = {}
for k in pairs(cfg) do keys[#keys + 1] = k end
table.sort(keys)
for _, k in ipairs(keys) do print("CFG " .. k .. "=" .. cfg[k]) end
print("BUTTONS=" .. buttons)
for _, r in ipairs(rules) do print("RULE " .. r) end
LUA
}

CATCHALL='RULE name=demiarch-hyprbars-disabled match:class=.* hyprbars:no_bar=true'

want_enabled() {
  case $2:$1 in
    both:*|floating:floating|tiling:tiling|UNSET:floating) return 0 ;;
    *) return 1 ;;
  esac
}

check_combo() {
  local mode=$1 setting=$2 out
  out=$(eval_common "$mode" "$setting") || return 1
  if want_enabled "$mode" "$setting"; then
    grep -qx 'CFG enabled=true' <<< "$out" || return 1
    grep -qx 'CFG bar_precedence_over_border=true' <<< "$out" || return 1
    grep -qx 'CFG bar_height=28' <<< "$out" || return 1
    grep -qx 'BUTTONS=3' <<< "$out" || return 1
    ! grep -q 'demiarch-hyprbars-disabled' <<< "$out" || return 1
    grep -q 'name=floating-no-bar-games' <<< "$out" || return 1
    grep -q 'name=floating-minimized-no-bar' <<< "$out" || return 1
    grep -q 'name=floating-no-bar-pip' <<< "$out"
  else
    grep -qx 'CFG enabled=false' <<< "$out" || return 1
    grep -qx 'CFG bar_precedence_over_border=true' <<< "$out" || return 1
    grep -qx 'BUTTONS=0' <<< "$out" || return 1
    grep -qxF "$CATCHALL" <<< "$out" || return 1
    [[ $(grep -c 'hyprbars:no_bar=true' <<< "$out") == 1 ]]
  fi
}

for setting in floating tiling both never UNSET; do
  for mode in floating tiling; do
    if want_enabled "$mode" "$setting"; then state=enabled; else state=disabled; fi
    check "title bars=$setting in ${mode^} mode: hyprbars $state, catch-all no_bar rule only when disabled" \
      check_combo "$mode" "$setting"
  done
done

# Mode switch: Floating -> Tiling with the default (floating) setting. Each load is a reload.
switch_hides_in_tiling() {
  local f t
  f=$(eval_common floating floating) || return 1
  t=$(eval_common tiling floating) || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$f" && grep -qx 'CFG enabled=true' <<< "$f" || return 1
  grep -qxF "$CATCHALL" <<< "$t" && grep -qx 'CFG enabled=false' <<< "$t"
}
check "switching Floating -> Tiling with title bars=floating adds the catch-all no_bar rule" switch_hides_in_tiling

switch_back_restores() {
  local t f
  t=$(eval_common tiling floating) || return 1
  f=$(eval_common floating floating) || return 1
  grep -qxF "$CATCHALL" <<< "$t" || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$f" && grep -qx 'BUTTONS=3' <<< "$f"
}
check "switching back Tiling -> Floating removes the catch-all rule and restores the buttons" switch_back_restores

setting_change_in_tiling() {
  local a b c
  a=$(eval_common tiling both) || return 1
  b=$(eval_common tiling never) || return 1
  c=$(eval_common tiling tiling) || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$a" || return 1
  grep -qxF "$CATCHALL" <<< "$b" || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$c" && grep -qx 'CFG enabled=true' <<< "$c"
}
check "in Tiling, changing title bars both -> never -> tiling adds and removes the catch-all rule" setting_change_in_tiling

plugin_absent() {
  local out
  out=$(eval_common tiling floating 0) || return 1
  ! grep -q '^CFG ' <<< "$out" && ! grep -q 'hyprbars:no_bar' <<< "$out" && grep -qx 'BUTTONS=0' <<< "$out"
}
check "without the hyprbars plugin loaded, no hyprbars config or no_bar rule is emitted" plugin_absent

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
