#!/usr/bin/env bash
# Regression tests for #392: a floating toggle button on the hyprbars title bar, so mouse
# users can switch a window between floating and tiled from the title bar.
# Loads mode-common.lua under a stubbed hl for all 4 title bar settings x both desktop modes
# and records every hyprbars button (colors, size, icon, action) in the order it is added.
# Buttons are added right to left, so the floating toggle, added last, is the leftmost button.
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

# eval_common MODE SETTING [PLUGIN_LOADED=1] [PALETTE=0]: print each added button as
# "BUTTON<TAB>bg<TAB>fg<TAB>size<TAB>icon<TAB>action". PALETTE=1 sets matugen colors.
eval_common() {
  local mode=$1 setting=$2 plugin=${3:-1} palette=${4:-0} home=$work/home
  rm -rf "$home"
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf '%s\n' "$mode" > "$home/.local/state/demiarch/desktop-mode"
  [[ $setting == UNSET ]] || printf '%s\n' "$setting" > "$home/.config/demiarch/hyprbars"
  HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config \
    PLUGIN_LOADED=$plugin PALETTE=$palette lua - "$common" <<'LUA'
local common = arg[1]
local plugin_loaded = os.getenv("PLUGIN_LOADED") == "1"
local buttons = {}

if os.getenv("PALETTE") == "1" then
  m_error = "rgba(111111ff)"
  m_on_error = "rgba(222222ff)"
  m_surface_container_highest = "rgba(333333ff)"
  m_on_surface = "rgba(444444ff)"
end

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
  plugin = plugin_loaded and { hyprbars = { add_button = function(b)
    buttons[#buttons + 1] = table.concat({
      tostring(b.bg_color), tostring(b.fg_color), tostring(b.size), tostring(b.icon),
      tostring(b.action),
    }, "\t")
  end } } or {},
  workspace_rule = function() end,
  window_rule = function() end,
  config = function() end,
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

for _, b in ipairs(buttons) do print("BUTTON\t" .. b) end
LUA
}

want_enabled() {
  case $2:$1 in
    both:*|floating:floating|tiling:tiling|UNSET:floating) return 0 ;;
    *) return 1 ;;
  esac
}

tab=$'\t'
close_btn="BUTTON${tab}rgba(ffb4abff)${tab}rgba(690005ff)${tab}14${tab}✕${tab}hyprctl dispatch 'hl.dsp.window.close()'"
max_btn="BUTTON${tab}rgba(35343aff)${tab}rgba(e4e1e9ff)${tab}14${tab}□${tab}hyprctl dispatch 'hl.dsp.window.fullscreen({ action = \"toggle\", mode = \"maximized\" })'"
min_prefix="BUTTON${tab}rgba(35343aff)${tab}rgba(e4e1e9ff)${tab}14${tab}–${tab}"
float_action="hyprctl dispatch 'hl.dsp.window.float({ action = \"toggle\" })'"
float_btn="BUTTON${tab}rgba(35343aff)${tab}rgba(e4e1e9ff)${tab}14${tab}❐${tab}${float_action}"

# buttons_ok OUT: four buttons, right to left: close, maximize, minimize, floating toggle.
buttons_ok() {
  local out=$1
  local -a lines
  mapfile -t lines <<< "$out"
  [[ ${#lines[@]} == 4 ]] || { echo "expected 4 buttons, got ${#lines[@]}: $out"; return 1; }
  [[ ${lines[0]} == "$close_btn" ]] || { echo "close: ${lines[0]}"; return 1; }
  [[ ${lines[1]} == "$max_btn" ]] || { echo "maximize: ${lines[1]}"; return 1; }
  [[ ${lines[2]} == "$min_prefix"*"/minimize.sh minimize" ]] || { echo "minimize: ${lines[2]}"; return 1; }
  [[ ${lines[3]} == "$float_btn" ]] || { echo "float: ${lines[3]}"; return 1; }
}

check_combo() {
  local mode=$1 setting=$2 out
  out=$(eval_common "$mode" "$setting") || return 1
  if want_enabled "$mode" "$setting"; then
    buttons_ok "$out"
  else
    [[ -z $out ]] || { echo "buttons emitted while title bars are off: $out"; return 1; }
  fi
}

for setting in floating tiling both never UNSET; do
  for mode in floating tiling; do
    if want_enabled "$mode" "$setting"; then
      check "title bars=$setting in ${mode^} mode: close, maximize, minimize, floating toggle" \
        check_combo "$mode" "$setting"
    else
      check "title bars=$setting in ${mode^} mode: no title bar buttons" \
        check_combo "$mode" "$setting"
    fi
  done
done

float_uses_lua_dispatch() {
  local out action
  out=$(eval_common tiling both) || return 1
  action=$(sed -n '4s/^BUTTON\t[^\t]*\t[^\t]*\t[^\t]*\t[^\t]*\t//p' <<< "$out")
  [[ $action == "$float_action" ]] || return 1
  # Hyprland 0.57.2 takes Lua dispatchers; the legacy "togglefloating" dispatcher is not used.
  [[ $action == "hyprctl dispatch 'hl.dsp.window."* ]] && ! grep -q 'togglefloating' <<< "$action"
}
check "floating toggle runs the Hyprland 0.57.2 Lua dispatcher hl.dsp.window.float toggle" \
  float_uses_lua_dispatch

float_matches_super_e() {
  grep -qF 'hl.bind("SUPER + E", hl.dsp.window.float({ action = "toggle" }))' "$common" &&
    grep -qF "action = [[$float_action]]" "$common"
}
check "floating toggle button uses the same toggle as Super+E" float_matches_super_e

palette_colors() {
  local out
  local -a lines
  out=$(eval_common floating both 1 1) || return 1
  mapfile -t lines <<< "$out"
  [[ ${#lines[@]} == 4 ]] || return 1
  [[ ${lines[3]} == "BUTTON${tab}rgba(333333ff)${tab}rgba(444444ff)${tab}14${tab}❐${tab}${float_action}" ]] ||
    { echo "float: ${lines[3]}"; return 1; }
  # Same colors as maximize and minimize.
  [[ ${lines[3]%%"${tab}"❐*} == "${lines[1]%%"${tab}"□*}" && ${lines[3]%%"${tab}"❐*} == "${lines[2]%%"${tab}"–*}" ]]
}
check "floating toggle uses the matugen surface colors of maximize and minimize" palette_colors

plugin_absent() {
  local out
  out=$(eval_common floating floating 0) || return 1
  [[ -z $out ]]
}
check "without the hyprbars plugin loaded, no buttons are added" plugin_absent

hyprbars_focuses_clicked_window() {
  local src=$repo/tests/fixtures/hyprbars-2e03a09/barDeco.cpp
  local focus press
  focus=$(grep -n 'fullWindowFocus(PWINDOW, Desktop::FOCUS_REASON_CLICK)' "$src" | tail -n1 | cut -d: -f1)
  press=$(grep -n 'if (doButtonPress(' "$src" | head -n1 | cut -d: -f1)
  [[ -n $focus && -n $press ]] && (( focus < press ))
}
check "hyprbars focuses the clicked window before running a button command" \
  hyprbars_focuses_clicked_window

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
