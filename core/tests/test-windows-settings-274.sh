#!/usr/bin/env bash
# Regression tests for #274: the Windows settings page (Settings Hub) with
#   1. Title bars (hyprbars): both, tiling, floating (default), or never (moved from #172).
#   2. Focus on hover (Hyprland input:follow_mouse): both, tiling (default), floating, or never.
#      Hover-focus is follow_mouse 1, click-to-focus is follow_mouse 2 (the value mode-common.lua
#      used for click-to-focus before #274).
# Covers mode-common.lua for every (mode, setting) pair, the windows.sh CLI (status, get, set,
# dry-run), live reload, the rofi page and its submenus, profile links, and the registry entry.
# Mock hyprctl, notify-send and rofi. No Hyprland session.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
common=$repo/desktops/shared/hypr/mode-common.lua
windows_sh=$repo/desktops/shared/hypr/windows.sh
settings_sh=$repo/desktops/shared/hypr/settings.sh
registry=$repo/desktops/shared/settings-apps

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# ── 1. Lua harness: mode-common.lua under every (mode, focus-on-hover, hyprbars) combination ──
eval_mode_common() {
  local mode=$1 focus_val=$2 hyprbars_val=${3:-UNSET} home=$work/lua-home
  rm -rf "$home"
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf '%s\n' "$mode" > "$home/.local/state/demiarch/desktop-mode"
  [[ $focus_val == UNSET ]] || printf '%s\n' "$focus_val" > "$home/.config/demiarch/focus-on-hover"
  [[ $hyprbars_val == UNSET ]] || printf '%s\n' "$hyprbars_val" > "$home/.config/demiarch/hyprbars"
  HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config lua - "$common" <<'LUA'
local common = arg[1]
local configs = {}
local hyprbars_enabled = "unset"
local function record_cfg(tbl, prefix)
  for k, v in pairs(tbl) do
    local key = prefix == "" and tostring(k) or (prefix .. "." .. tostring(k))
    if type(v) == "table" and v[1] == nil then
      record_cfg(v, key)
    else
      configs[key] = tostring(v)
    end
  end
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
  plugin = { hyprbars = { add_button = function() end } },
  workspace_rule = function() end,
  window_rule = function() end,
  config = function(c)
    record_cfg(c, "")
    if c.plugin and c.plugin.hyprbars and c.plugin.hyprbars.enabled ~= nil then
      hyprbars_enabled = tostring(c.plugin.hyprbars.enabled)
    end
  end,
  get_config = function(k)
    if k == "plugin.hyprbars.bar_height" then return 28 end
    return nil
  end,
  on = function() end,
  bind = function() end,
  dispatch = function() end,
  exec_cmd = function() end,
  get_active_window = function() return nil end,
}
dofile(common)
print("FOLLOW_MOUSE=" .. tostring(configs["input.follow_mouse"]))
print("HYPRBARS_ENABLED=" .. hyprbars_enabled)
LUA
}

follow_is() {
  local out
  out=$(eval_mode_common "$1" "$2") || return 1
  grep -qx "FOLLOW_MOUSE=$3" <<< "$out"
}

check "focus unset defaults to tiling: click-to-focus (2) in Floating" follow_is floating UNSET 2
check "focus unset defaults to tiling: hover-focus (1) in Tiling" follow_is tiling UNSET 1
check "focus=tiling: click-to-focus (2) in Floating" follow_is floating tiling 2
check "focus=tiling: hover-focus (1) in Tiling" follow_is tiling tiling 1
check "focus=floating: hover-focus (1) in Floating" follow_is floating floating 1
check "focus=floating: click-to-focus (2) in Tiling" follow_is tiling floating 2
check "focus=both: hover-focus (1) in Floating" follow_is floating both 1
check "focus=both: hover-focus (1) in Tiling" follow_is tiling both 1
check "focus=never: click-to-focus (2) in Floating" follow_is floating never 2
check "focus=never: click-to-focus (2) in Tiling" follow_is tiling never 2
check "focus invalid value falls back to tiling (Floating: 2)" follow_is floating bogus 2
check "focus invalid value falls back to tiling (Tiling: 1)" follow_is tiling bogus 1

titlebars_unchanged() {
  local out
  out=$(eval_mode_common tiling UNSET floating) || return 1
  grep -qx "HYPRBARS_ENABLED=false" <<< "$out" || return 1
  grep -qx "FOLLOW_MOUSE=1" <<< "$out" || return 1
  out=$(eval_mode_common floating both both) || return 1
  grep -qx "HYPRBARS_ENABLED=true" <<< "$out" || return 1
  grep -qx "FOLLOW_MOUSE=1" <<< "$out" || return 1
  out=$(eval_mode_common floating never never) || return 1
  grep -qx "HYPRBARS_ENABLED=false" <<< "$out"
}
check "Title bars keep their #172 behavior next to Focus on hover" titlebars_unchanged

# Without a saved mode, the install's starting mode decides (mode.lua sets demiarch_default_mode).
install_default_mode() {
  local home=$work/lua-default start=$1 want=$2
  rm -rf "$home"; mkdir -p "$home/.config/demiarch"
  local out
  out=$(HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config lua - "$common" "$start" <<'LUA'
local configs = {}
hl = {
  config = function(c) if c.input and c.input.follow_mouse then configs.fm = c.input.follow_mouse end end,
  plugin = { hyprbars = { add_button = function() end } },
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
  workspace_rule = function() end,
  window_rule = function() end,
  get_config = function() return nil end,
  on = function() end,
  bind = function() end,
  dispatch = function() end,
  exec_cmd = function() end,
  get_active_window = function() return nil end,
}
demiarch_default_mode = arg[2]
dofile(arg[1])
print(tostring(configs.fm))
LUA
) || return 1
  [[ $out == "$want" ]]
}
check "no saved mode: a Tiling install gets hover-focus (1) by default" install_default_mode tiling 1
check "no saved mode: a Floating install gets click-to-focus (2) by default" install_default_mode floating 2

# ── 2. windows.sh CLI ────────────────────────────────────────────────────────────────────
w_home=$work/w-home
w_bin=$work/w-bin
w_run=$work/w-run
w_log=$work/w.log
mkdir -p "$w_home/.config" "$w_home/.local/state/demiarch" "$w_bin" "$w_run"

cat > "$w_bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$W_LOG"
MOCK
cat > "$w_bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
printf 'notify-send %s\n' "$*" >> "$W_LOG"
MOCK
cat > "$w_bin/rofi" <<'MOCK'
#!/usr/bin/env bash
n=$(cat "$W_ROFI_COUNT" 2>/dev/null || echo 0)
n=$((n + 1)); echo "$n" > "$W_ROFI_COUNT"
cat > "$W_ROFI_ROWS.$n"
printf '%s\n' "$*" > "$W_ROFI_ARGS.$n"
answer=""
if [[ -s $W_ROFI_ANSWERS ]]; then
  answer=$(head -n 1 "$W_ROFI_ANSWERS")
  tail -n +2 "$W_ROFI_ANSWERS" > "$W_ROFI_ANSWERS.next" && mv "$W_ROFI_ANSWERS.next" "$W_ROFI_ANSWERS"
fi
[[ -n $answer && $answer != esc ]] || exit 1
printf '%s\n' "$answer"
MOCK
chmod +x "$w_bin"/*

run_w() {
  env PATH="$w_bin:$PATH" HOME="$w_home" XDG_CONFIG_HOME="$w_home/.config" XDG_STATE_HOME="$w_home/.local/state" \
    XDG_RUNTIME_DIR="$w_run" HYPRLAND_INSTANCE_SIGNATURE=test W_LOG="$w_log" \
    W_ROFI_COUNT="$work/rofi-count" W_ROFI_ROWS="$work/rofi-rows" W_ROFI_ARGS="$work/rofi-args" \
    W_ROFI_ANSWERS="$work/rofi-answers" bash "$windows_sh" "$@"
}
menu_start() { rm -f "$work"/rofi-*; : > "$w_log"; printf '%s\n' "$@" > "$work/rofi-answers"; }

printf 'floating\n' > "$w_home/.local/state/demiarch/desktop-mode"

defaults() {
  [[ $(run_w get title-bars) == floating && $(run_w get focus-on-hover) == tiling && $(run_w get follow-dragged-window) == never ]] \
    && [[ $(run_w get) == "$(printf 'title-bars: floating\nfocus-on-hover: tiling\nfollow-dragged-window: never\nlayout: dwindle')" ]] \
    && [[ $(run_w status) == "$(printf 'Title bars: floating\nFocus on hover: tiling\nFollow dragged window: never\nLayout: dwindle\nMode: floating\nfollow_mouse: 2')" ]]
}
check "defaults: Title bars floating, Focus on hover tiling, Follow dragged window never; status shows click-to-focus (2) in Floating" defaults

set_focus_both() {
  : > "$w_log"
  run_w set focus-on-hover both >/dev/null || return 1
  [[ $(cat "$w_home/.config/demiarch/focus-on-hover") == both && $(run_w get focus-on-hover) == both ]] \
    && grep -qx "hyprctl reload" "$w_log" \
    && [[ $(run_w status | tail -n 1) == "follow_mouse: 1" ]]
}
check "set focus-on-hover both saves, reloads Hyprland, and Floating gets hover-focus (1)" set_focus_both

set_focus_never_alias() {
  run_w set focus never >/dev/null || return 1
  [[ $(run_w get focus-on-hover) == never && $(run_w status | tail -n 1) == "follow_mouse: 2" ]]
}
check "set focus never (alias) saves; Floating keeps click-to-focus (2)" set_focus_never_alias

tiling_mode_status() {
  printf 'tiling\n' > "$w_home/.local/state/demiarch/desktop-mode"
  run_w set focus-on-hover tiling >/dev/null || return 1
  local a b
  a=$(run_w status | tail -n 2 | tr '\n' ' ')
  run_w set focus-on-hover floating >/dev/null || return 1
  b=$(run_w status | tail -n 1)
  printf 'floating\n' > "$w_home/.local/state/demiarch/desktop-mode"
  [[ $a == "Mode: tiling follow_mouse: 1 " && $b == "follow_mouse: 2" ]]
}
check "status follows the desktop mode: tiling + focus tiling is 1, tiling + focus floating is 2" tiling_mode_status

set_titlebars() {
  : > "$w_log"
  run_w set title-bars both >/dev/null || return 1
  [[ $(cat "$w_home/.config/demiarch/hyprbars") == both ]] && grep -qx "hyprctl reload" "$w_log" \
    && [[ $(HOME=$w_home XDG_CONFIG_HOME=$w_home/.config bash "$repo/desktops/shared/hypr/titlebars.sh" current) == both ]]
}
check "set title-bars both writes the #172 hyprbars file that titlebars.sh reads, and reloads" set_titlebars

dry_run() {
  local before after out
  before=$(cat "$w_home/.config/demiarch/focus-on-hover")
  : > "$w_log"
  out=$(run_w set focus-on-hover both --dry-run) || return 1
  after=$(cat "$w_home/.config/demiarch/focus-on-hover")
  [[ $before == "$after" && $out == "dry-run: would set Focus on hover from $before to both and reload Hyprland" ]] \
    || return 1
  ! grep -q "hyprctl" "$w_log" || return 1
  out=$(run_w --dry-run set focus-on-hover "$before") || return 1
  [[ $out == "dry-run: Focus on hover is already $before; nothing would change" ]] || return 1
  out=$(run_w set title-bars never dry-run) || return 1
  [[ $out == "dry-run: would set Title bars from both to never and reload Hyprland" ]] \
    && [[ $(cat "$w_home/.config/demiarch/hyprbars") == both ]] && ! grep -q "hyprctl" "$w_log"
}
check "dry-run reports the change (before or after set) and writes and reloads nothing" dry_run

rejects() {
  local rc
  run_w set focus-on-hover sometimes 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  run_w set brightness both 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  run_w set title-bars 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  run_w get nope 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  run_w frobnicate 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  run_w status --dry-run 2>/dev/null; rc=$?; [[ $rc != 0 ]] || return 1
  [[ $(run_w get focus-on-hover) == floating && $(run_w get title-bars) == both ]]
}
check "invalid values, unknown settings, missing values and stray --dry-run fail and change nothing" rejects

invalid_saved_falls_back() {
  printf 'weird\n' > "$w_home/.config/demiarch/focus-on-hover"
  local v; v=$(run_w get focus-on-hover)
  printf 'floating\n' > "$w_home/.config/demiarch/focus-on-hover"
  [[ $v == tiling ]]
}
check "an invalid saved Focus on hover reads as the default tiling" invalid_saved_falls_back

follow_drag_cli() {
  local out
  out=$(run_w set follow-dragged-window when-empty --dry-run) || return 1
  [[ $out == "dry-run: would set Follow dragged window from never to empty and reload demiarch-bar" ]] \
    && [[ $(run_w get follow-dragged-window) == never ]] || return 1
  local st
  run_w set follow-dragged-window when-empty >/dev/null || return 1
  st=$(run_w status)
  [[ $(run_w get follow-dragged-window) == empty ]] \
    && [[ $(HOME=$w_home XDG_CONFIG_HOME=$w_home/.config python3 "$repo/desktops/shared/hypr/demiarch-bar.py" get follow_dragged_window) == empty ]] \
    && [[ $st == *$'\nFollow dragged window: empty\n'* ]] || return 1
  run_w set follow-drag always >/dev/null || return 1
  [[ $(run_w get follow-dragged-window) == always ]] || return 1
  ! run_w set follow-dragged-window sometimes 2>/dev/null || return 1
  [[ $(run_w get follow-dragged-window) == always ]] || return 1
  printf '{"follow_dragged_window": "bogus"}\n' > "$w_home/.config/demiarch/bar.json"
  [[ $(run_w get follow-dragged-window) == never ]] || return 1
  run_w set follow-dragged-window never >/dev/null || return 1
}
check "follow-dragged-window CLI: dry-run, alias normalization, bar.json persistence, invalid rejection and fallback" follow_drag_cli

# ── 3. native GTK menu: the Windows page and its submenus ───────────────────────────────
cat > "$w_bin/mock-menu" <<'MOCK'
#!/usr/bin/env bash
n=$(cat "$W_MENU_COUNT" 2>/dev/null || echo 0)
n=$((n + 1)); echo "$n" > "$W_MENU_COUNT"
cat > "$W_MENU_ROWS.$n"
printf '%s\n' "$*" > "$W_MENU_ARGS.$n"
answer=""
if [[ -s $W_MENU_ANSWERS ]]; then
  answer=$(head -n 1 "$W_MENU_ANSWERS")
  tail -n +2 "$W_MENU_ANSWERS" > "$W_MENU_ANSWERS.next" && mv "$W_MENU_ANSWERS.next" "$W_MENU_ANSWERS"
fi
[[ -n $answer ]] || exit 1
printf '%s\n' "$answer"
MOCK
chmod +x "$w_bin/mock-menu"

run_w_menu() {
  HOME="$w_home" XDG_CONFIG_HOME="$w_home/.config" XDG_RUNTIME_DIR="$w_run" \
    HYPRLAND_INSTANCE_SIGNATURE=test-sig PATH="$w_bin:/usr/bin:/bin" \
    DEMIARCH_MENU_BIN="$w_bin/mock-menu" \
    W_MENU_COUNT="$work/menu-count" W_MENU_ROWS="$work/menu-rows" W_MENU_ARGS="$work/menu-args" \
    W_MENU_ANSWERS="$work/menu-answers" bash "$windows_sh" "$@"
}
menu_start() { rm -f "$work"/menu-*; : > "$w_log"; printf '%s\n' "$@" > "$work/menu-answers"; }

menu_top_and_save() {
  run_w set title-bars floating >/dev/null
  run_w set focus-on-hover tiling >/dev/null
  menu_start "title-bars" "both" ""
  run_w_menu --anchor northwest >/dev/null
  [[ $(cat "$work/menu-count") == 3 ]] \
    && grep -q -- '--menu-id windows --title Windows --anchor northwest' "$work/menu-args.1" \
    && grep -q $'^title-bars\tTitle bars\t.*\tfloating$' "$work/menu-rows.1" \
    && grep -q $'^focus-on-hover\tFocus on hover\t.*\ttiling$' "$work/menu-rows.1" \
    && grep -q -- '--menu-id windows-title-bars --title Title bars --subtitle floating --anchor northwest' "$work/menu-args.2" \
    && grep -q $'^floating\tfloating\t.*\tcurrent$' "$work/menu-rows.2" \
    && [[ $(run_w get title-bars) == both ]] \
    && grep -q $'^title-bars\tTitle bars\t.*\tboth$' "$work/menu-rows.3"
}
check "menu: Windows page lists both settings, opens Title bars submenu, saves, and refreshes" menu_top_and_save

menu_focus_submenu() {
  menu_start "focus-on-hover" "both" ""
  run_w_menu menu >/dev/null
  grep -q -- '--menu-id windows-focus-on-hover --title Focus on hover --subtitle tiling' "$work/menu-args.2" \
    && grep -q $'^tiling\ttiling\t.*\tcurrent$' "$work/menu-rows.2" \
    && [[ $(run_w get focus-on-hover) == both ]]
}
check "menu: Focus on hover submenu marks current value and saves choice" menu_focus_submenu

menu_escape_goes_back() {
  menu_start "title-bars" "" ""
  run_w_menu menu >/dev/null
  [[ $(cat "$work/menu-count") == 3 && $(run_w get title-bars) == both ]]
}
check "Escape in a submenu goes back to the Windows page and changes nothing" menu_escape_goes_back

menu_direct_focus() {
  menu_start "never"
  run_w_menu focus-on-hover >/dev/null
  [[ $(cat "$work/menu-count") == 1 && $(run_w get focus-on-hover) == never ]]
}
check "windows.sh focus-on-hover opens that submenu directly and exits after the choice" menu_direct_focus

menu_follow_drag_submenu() {
  run_w set follow-dragged-window never >/dev/null
  menu_start "follow-dragged-window" "empty" ""
  # A bare windows.sh now opens the GTK3 settings window (#326); "menu" keeps the popup page.
  run_w_menu menu >/dev/null
  grep -q $'^follow-dragged-window\tFollow dragged window\t.*\tnever$' "$work/menu-rows.1" \
    && grep -q -- '--menu-id windows-follow-dragged-window --title Follow dragged window --subtitle never' "$work/menu-args.2" \
    && grep -q $'^never\tNever\t.*\tcurrent$' "$work/menu-rows.2" \
    && grep -q $'^empty\tWhen workspace is left empty\t' "$work/menu-rows.2" \
    && grep -q $'^always\tAlways\t' "$work/menu-rows.2" \
    && [[ $(run_w get follow-dragged-window) == empty ]] \
    && grep -q $'^follow-dragged-window\tFollow dragged window\t.*\tempty$' "$work/menu-rows.3"
}
check "menu: Follow dragged window submenu shows all 3 modes, marks current, saves and refreshes" menu_follow_drag_submenu

menu_direct_follow_drag() {
  menu_start "always"
  run_w_menu follow-dragged-window >/dev/null
  [[ $(cat "$work/menu-count") == 1 && $(run_w get follow-dragged-window) == always ]]
}
check "windows.sh follow-dragged-window opens that submenu directly and exits after the choice" menu_direct_follow_drag

# ── 4. Wiring: profiles, Settings Hub, registry entry, stale link cleanup ─────────────────
profiles_link_windows() {
  local p
  for p in floating tiling; do
    grep -q "shared/hypr/windows.sh:hypr/windows.sh" "$repo/desktops/$p/profile.conf" || return 1
    grep -q "shared/hypr/windows-settings.py:hypr/windows-settings.py" "$repo/desktops/$p/profile.conf" || return 1
    grep -q "shared/hypr/titlebars.sh:hypr/titlebars.sh" "$repo/desktops/$p/profile.conf" || return 1
  done
  [[ -x $windows_sh && -x $repo/desktops/shared/hypr/windows-settings.py ]]
}
check "windows.sh and windows-settings.py are executable and linked in both floating and tiling profiles" profiles_link_windows

settings_wires_windows() {
  ! grep -qF '${words[0]} == windows.sh' "$settings_sh"
}
check "settings.sh opens windows.sh as a full window without a corner anchor (#326)" settings_wires_windows

registry_windows() {
  [[ ! -e $registry/demiarch-title-bars.desktop ]] || return 1
  local f=$registry/demiarch-windows.desktop
  desktop-file-validate "$f" || return 1
  grep -qx 'Name=Windows' "$f" && grep -qx 'GenericName=Settings' "$f" \
    && grep -qx 'X-demiArch-Action=windows.sh' "$f" && grep -qx 'X-demiArch-Order=25' "$f" \
    && ! grep -i '^\(Name\|GenericName\|Comment\|Keywords\)=' "$f" | grep -qi demiarch
}
check "registry: Windows replaces Title bars, validates, GenericName=Settings, no demiArch branding (#252)" \
  registry_windows

stale_title_bars_link_removed() {
  local home=$work/converge-home apps
  apps=$home/.local/share/applications
  mkdir -p "$apps"
  ln -s "$registry/demiarch-title-bars.desktop" "$apps/demiarch-title-bars.desktop"
  (
    export DEMIARCH_ROOT=$repo HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state DEMIARCH_USER=$USER
    # shellcheck source=core/lib/common.sh
    source "$repo/lib/common.sh"
    # shellcheck source=core/lib/desktop.sh
    source "$repo/lib/desktop.sh"
    desktop_link_settings_apps
  ) >/dev/null 2>&1 || return 1
  [[ ! -L $apps/demiarch-title-bars.desktop && -L $apps/demiarch-windows.desktop ]]
}
check "converge removes the old Title bars launcher link and links the Windows entry" stale_title_bars_link_removed

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
