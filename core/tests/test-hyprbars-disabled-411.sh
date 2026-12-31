#!/usr/bin/env bash
# Regression tests for #411: with Title bars set to Floating only, hyprbars still drew title
# bars in Tiling mode (outside the window border), on new windows as well as open ones.
# When title bars are off for the active mode, mode-common.lua adds a catch-all
# hyprbars:no_bar rule (match class .*), besides plugin.hyprbars.enabled = false, and detects
# hyprbars via hl.plugin.hyprbars as well as hl.get_config so the rule is not skipped if
# plugin config is not readable via hl.get_config at parse time.
# Loads mode-common.lua under a stubbed hl for all 4 title bar settings x both desktop modes,
# including a mode switch, a settings change followed by a reload, and get_config returning nil.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
common=$repo/desktops/shared/hypr/mode-common.lua
mode_tool=$repo/tools/mode

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# eval_common MODE SETTING [PLUGIN_LOADED=1] [CONFIG_READY=PLUGIN_LOADED] [CONFIG_KEY=dot]:
# print the hyprbars config and window rules.
eval_common() {
  local mode=$1 setting=$2 plugin=${3:-1} cfg_ready=${4:-${3:-1}} cfg_key=${5:-dot}
  local home=$work/home
  rm -rf "$home"
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf '%s\n' "$mode" > "$home/.local/state/demiarch/desktop-mode"
  [[ $setting == UNSET ]] || printf '%s\n' "$setting" > "$home/.config/demiarch/hyprbars"
  HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config \
    PLUGIN_LOADED=$plugin CONFIG_READY=$cfg_ready CONFIG_KEY=$cfg_key lua - "$common" <<'LUA'
local common = arg[1]
local plugin_loaded = os.getenv("PLUGIN_LOADED") == "1"
local config_ready = os.getenv("CONFIG_READY") == "1"
local config_key = os.getenv("CONFIG_KEY") or "dot"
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
  plugin = plugin_loaded and { hyprbars = { add_button = function() buttons = buttons + 1 end } } or {},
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
    if not config_ready then return nil end
    if config_key == "colon" and k == "plugin:hyprbars:bar_height" then return 15 end
    if config_key == "dot" and k == "plugin.hyprbars.bar_height" then return 15 end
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
  local mode=$1 setting=$2 plugin=${3:-1} cfg_ready=${4:-1} out
  out=$(eval_common "$mode" "$setting" "$plugin" "$cfg_ready") || return 1
  if want_enabled "$mode" "$setting"; then
    grep -qx 'CFG enabled=true' <<< "$out" || return 1
    grep -qx 'CFG bar_precedence_over_border=true' <<< "$out" || return 1
    grep -qx 'CFG bar_height=28' <<< "$out" || return 1
    grep -qx 'BUTTONS=4' <<< "$out" || return 1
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
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$f" && grep -qx 'BUTTONS=4' <<< "$f"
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

# Regression for #411 follow-up: hl.get_config returns nil for plugin config before/during parse,
# while hl.plugin.hyprbars is present. The catch-all no_bar rule must still be emitted in Tiling
# with "Floating only", and Floating / "both" ("Always") must stay enabled.
nil_get_config_tiling_floating() {
  check_combo tiling floating 1 0
}
check "with hl.get_config returning nil for plugin config, Tiling + floating still emits the catch-all no_bar rule" \
  nil_get_config_tiling_floating

nil_get_config_floating_and_both() {
  check_combo floating floating 1 0 && check_combo tiling both 1 0 && check_combo floating both 1 0
}
check "with hl.get_config returning nil for plugin config, Floating and both (Always) keep their bars" \
  nil_get_config_floating_and_both

nil_get_config_mode_switch_roundtrip() {
  local f t f2
  f=$(eval_common floating floating 1 0) || return 1
  t=$(eval_common tiling floating 1 0) || return 1
  f2=$(eval_common floating floating 1 0) || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$f" && grep -qx 'BUTTONS=4' <<< "$f" || return 1
  grep -qxF "$CATCHALL" <<< "$t" && grep -qx 'CFG enabled=false' <<< "$t" || return 1
  ! grep -q 'demiarch-hyprbars-disabled' <<< "$f2" && grep -qx 'BUTTONS=4' <<< "$f2"
}
check "with hl.get_config returning nil, Floating -> Tiling -> Floating toggles the catch-all rule and buttons" \
  nil_get_config_mode_switch_roundtrip

colon_key_fallback() {
  local out
  out=$(eval_common tiling floating 0 1 colon) || return 1
  grep -qxF "$CATCHALL" <<< "$out" && grep -qx 'CFG enabled=false' <<< "$out"
}
check "colon-delimited plugin:hyprbars:bar_height key also triggers the no_bar rule" colon_key_fallback

# Mode switch tool reloads Hyprland so existing windows re-evaluate window rules (hyprbars:no_bar).
mode_switch_reloads_existing_windows() {
  local mhome=$work/mode-home mbin=$work/mode-bin log=$work/hyprctl.log
  rm -rf "$mhome" "$mbin" "$log"
  mkdir -p "$mhome/.local/state/demiarch" "$mhome/.config/demiarch" "$mbin"
  printf 'floating\n' > "$mhome/.local/state/demiarch/desktop-mode"
  printf 'floating\n' > "$mhome/.config/demiarch/hyprbars"
  cat > "$mbin/hyprctl" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$LOG_FILE"
case $1 in
  clients) printf '[{"address":"0x1234","mapped":true,"hidden":false,"floating":true,"pinned":false,"fullscreen":0,"workspace":{"id":1,"name":"1"},"at":[100,100],"size":[800,600],"class":"kitty","tags":[]}]\n' ;;
  monitors) printf '[{"id":0,"name":"eDP-1","width":1920,"height":1080,"scale":1,"x":0,"y":0,"reserved":[0,0,0,0],"focused":true,"activeWorkspace":{"id":1,"name":"1"}}]\n' ;;
  getoption) printf '{"str":"dwindle"}\n' ;;
  activewindow) printf '{"address":"0x1234"}\n' ;;
  *) printf 'ok\n' ;;
esac
SH
  chmod +x "$mbin/hyprctl"
  DEMIARCH_ROOT=$repo LOG_FILE=$log HOME=$mhome XDG_STATE_HOME=$mhome/.local/state XDG_CONFIG_HOME=$mhome/.config \
    XDG_RUNTIME_DIR=$work/runtime HYPRLAND_INSTANCE_SIGNATURE=test PATH="$mbin:$PATH" \
    bash "$mode_tool" tiling >/dev/null || return 1
  grep -qx 'reload' "$log" || return 1
  grep -q 'hl.dsp.window.float({ action = "unset", window = "address:0x1234" })' "$log" || return 1
  # After reload, mode-common.lua sees desktop-mode=tiling and emits the catch-all no_bar rule.
  local out
  out=$(eval_common "$(cat "$mhome/.local/state/demiarch/desktop-mode")" floating 1 0) || return 1
  grep -qxF "$CATCHALL" <<< "$out"
}
check "switching to Tiling reloads Hyprland so existing windows re-evaluate the no_bar rule" \
  mode_switch_reloads_existing_windows

plugin_absent() {
  local out
  out=$(eval_common tiling floating 0 0) || return 1
  ! grep -q '^CFG ' <<< "$out" && ! grep -q 'hyprbars:no_bar' <<< "$out" && grep -qx 'BUTTONS=0' <<< "$out"
}
check "without the hyprbars plugin loaded, no hyprbars config or no_bar rule is emitted" plugin_absent

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
