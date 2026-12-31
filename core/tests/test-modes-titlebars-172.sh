#!/usr/bin/env bash
# Regression tests for #172:
#   1. Floating and Tiling differ only in whether windows float by default.
#   2. Title bars (hyprbars) setting: both, tiling, floating (default), or never,
#      wired into Settings Hub, titlebars.sh, and mode-common.lua.
#   3. Fresh installs start in Floating mode without overwriting existing Tiling users.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
common=$repo/desktops/shared/hypr/mode-common.lua
titlebars_sh=$repo/desktops/shared/hypr/titlebars.sh

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# ── 1. Lua harness evaluating mode-common.lua under every (mode, hyprbars) combination ────
eval_mode_common() {
  local mode=$1 hyprbars_val=$2 home=$work/lua-home
  rm -rf "$home"
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf '%s\n' "$mode" > "$home/.local/state/demiarch/desktop-mode"
  if [[ $hyprbars_val != UNSET ]]; then
    printf '%s\n' "$hyprbars_val" > "$home/.config/demiarch/hyprbars"
  fi
  HOME=$home XDG_STATE_HOME=$home/.local/state XDG_CONFIG_HOME=$home/.config lua - "$common" <<'LUA'
local common = arg[1]
local binds = {}
local rules = {}
local configs = {}
local hyprbars_enabled = "unset"
local hyprbars_buttons = 0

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
  plugin = {
    hyprbars = {
      add_button = function() hyprbars_buttons = hyprbars_buttons + 1 end,
    },
  },
  workspace_rule = function() end,
  window_rule = function(r) rules[#rules + 1] = r.name or "" end,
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
  bind = function(key) binds[#binds + 1] = key end,
  dispatch = function() end,
  exec_cmd = function() end,
  get_active_window = function() return nil end,
}

dofile(common)

table.sort(binds)
table.sort(rules)
print("HYPRBARS_ENABLED=" .. hyprbars_enabled)
print("HYPRBARS_BUTTONS=" .. tostring(hyprbars_buttons))
print("BINDS=" .. table.concat(binds, ","))
print("RULES=" .. table.concat(rules, ","))
print("LAYOUT=" .. tostring(configs["general.layout"]))
print("FOLLOW_MOUSE=" .. tostring(configs["input.follow_mouse"]))
print("NO_WARPS=" .. tostring(configs["cursor.no_warps"]))
print("HIDE_ON_KEY=" .. tostring(configs["cursor.hide_on_key_press"]))
print("NO_FOCUS_FALLBACK=" .. tostring(configs["general.no_focus_fallback"]))
print("FOCUS_ON_ACTIVATE=" .. tostring(configs["misc.focus_on_activate"]))
LUA
}

modes_identical_except_float() {
  local f t
  f=$(eval_mode_common floating never) || return 1
  t=$(eval_mode_common tiling never) || return 1
  # FOLLOW_MOUSE is left out: since #274 the default Focus on hover (tiling) differs by mode.
  for key in BINDS LAYOUT NO_WARPS HIDE_ON_KEY NO_FOCUS_FALLBACK FOCUS_ON_ACTIVATE; do
    [[ $(grep "^$key=" <<< "$f") == $(grep "^$key=" <<< "$t") ]] || return 1
  done
  grep -q 'floating-float' <<< "$(grep '^RULES=' <<< "$f")" || return 1
  ! grep -q 'floating-float' <<< "$(grep '^RULES=' <<< "$t")" || return 1
  grep -q 'floating-minimized' <<< "$(grep '^RULES=' <<< "$f")" || return 1
  grep -q 'floating-minimized' <<< "$(grep '^RULES=' <<< "$t")"
}
check "Floating and Tiling share identical binds/layout/cursor/focus behavior and differ only in default-floating rules (#172)"   modes_identical_except_float

check_hyprbars_matrix() {
  local mode=$1 setting=$2 want=$3 out
  out=$(eval_mode_common "$mode" "$setting") || return 1
  grep -qx "HYPRBARS_ENABLED=$want" <<< "$out" || return 1
  if [[ $want == true ]]; then
    grep -qx "HYPRBARS_BUTTONS=4" <<< "$out"
  else
    grep -qx "HYPRBARS_BUTTONS=0" <<< "$out"
  fi
}

check "hyprbars unset defaults to floating: enabled in Floating" check_hyprbars_matrix floating UNSET true
check "hyprbars unset defaults to floating: disabled in Tiling" check_hyprbars_matrix tiling UNSET false
check "hyprbars=floating: enabled in Floating" check_hyprbars_matrix floating floating true
check "hyprbars=floating: disabled in Tiling" check_hyprbars_matrix tiling floating false
check "hyprbars=tiling: disabled in Floating" check_hyprbars_matrix floating tiling false
check "hyprbars=tiling: enabled in Tiling" check_hyprbars_matrix tiling tiling true
check "hyprbars=both: enabled in Floating" check_hyprbars_matrix floating both true
check "hyprbars=both: enabled in Tiling" check_hyprbars_matrix tiling both true
check "hyprbars=never: disabled in Floating" check_hyprbars_matrix floating never false
check "hyprbars=never: disabled in Tiling" check_hyprbars_matrix tiling never false
check "hyprbars invalid value falls back to floating (enabled in Floating)" check_hyprbars_matrix floating bogus true
check "hyprbars invalid value falls back to floating (disabled in Tiling)" check_hyprbars_matrix tiling bogus false

# ── 2. titlebars.sh CLI, live reload, and rofi menu ─────────────────────────────────────
tb_home=$work/tb-home
tb_bin=$work/tb-bin
tb_run=$work/tb-run
tb_log=$work/tb.log
mkdir -p "$tb_home/.config" "$tb_bin" "$tb_run"

cat > "$tb_bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s
' "$*" >> "$TB_LOG"
MOCK
cat > "$tb_bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
printf 'notify-send %s
' "$*" >> "$TB_LOG"
MOCK
cat > "$tb_bin/rofi" <<'MOCK'
#!/usr/bin/env bash
cat > "$TB_ROFI_ROWS"
printf '%s
' "$*" > "$TB_ROFI_ARGS"
[[ -s $TB_ROFI_ANSWER ]] && cat "$TB_ROFI_ANSWER"
MOCK
chmod +x "$tb_bin"/*

run_tb() {
  env PATH="$tb_bin:$PATH" HOME="$tb_home" XDG_CONFIG_HOME="$tb_home/.config"     XDG_RUNTIME_DIR="$tb_run" HYPRLAND_INSTANCE_SIGNATURE=test     TB_LOG="$tb_log" TB_ROFI_ROWS="$work/rofi-rows" TB_ROFI_ARGS="$work/rofi-args"     TB_ROFI_ANSWER="$work/rofi-answer"     bash "$titlebars_sh" "$@"
}

tb_default_floating() { [[ $(run_tb current) == floating ]]; }
check "titlebars.sh current defaults to floating when unset" tb_default_floating

tb_set_both() {
  : > "$tb_log"
  run_tb set both >/dev/null
  [[ $(cat "$tb_home/.config/demiarch/hyprbars") == both && $(run_tb current) == both ]]     && grep -qx "hyprctl reload" "$tb_log"
}
check "titlebars.sh set both persists and reloads Hyprland" tb_set_both

tb_set_tiling() {
  : > "$tb_log"
  run_tb set tiling >/dev/null
  [[ $(run_tb current) == tiling ]] && grep -qx "hyprctl reload" "$tb_log"
}
check "titlebars.sh set tiling persists and reloads Hyprland" tb_set_tiling

tb_set_never() {
  : > "$tb_log"
  run_tb set never >/dev/null
  [[ $(run_tb current) == never ]] && grep -qx "hyprctl reload" "$tb_log"
}
check "titlebars.sh set never persists and reloads Hyprland" tb_set_never

tb_reject_invalid() {
  ! run_tb set invalid 2>/dev/null && [[ $(run_tb current) == never ]]
}
check "titlebars.sh set rejects invalid values" tb_reject_invalid

tb_settings_window_works() {
  : > "$tb_log"
  local real_py
  real_py=$(command -v python3) || return 1
  cat > "$tb_bin/python3" <<'MOCK'
#!/usr/bin/env bash
if [ -n "$DEMIARCH_ROFI_ANCHOR" ]; then
  echo "unexpected corner anchor" >> "$TB_WORK/tb-redirect.log"
  exit 1
fi
printf '%s\n' "$*" >> "$TB_WORK/tb-redirect.log"
MOCK
  chmod +x "$tb_bin/python3"
  cat > "$work/mock-menu" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" > "$WORK_DIR/menu-args"
cat > "$WORK_DIR/menu-rows"
MOCK
  chmod +x "$work/mock-menu"

  # Every way of opening Title bars goes to that setting on the Windows page.
  local expected="$repo/desktops/shared/hypr/settings-window.py windows --setting windows/title-bars"
  local result=0
  : > "$work/tb-redirect.log"
  TB_WORK="$work" DEMIARCH_ROFI_ANCHOR=northwest DEMIARCH_MENU_BIN="$work/mock-menu" WORK_DIR="$work" \
    redirect_tb || result=1
  rm -f "$tb_bin/python3"
  (( result == 0 )) || return 1
  [[ $(wc -l < "$work/tb-redirect.log") == 3 ]] || return 1
  ! grep -vxF "$expected" "$work/tb-redirect.log" >/dev/null || return 1
  [[ ! -e $work/menu-args ]] || return 1
  # Opening Settings leaves the saved choice alone.
  [[ $(run_tb current) == never && ! -s $tb_log ]] || return 1

  # The destination is a real search entry, and the Windows page offers all four choices
  # with the current one selected. Saving through that page updates the same file and reloads.
  PATH="$tb_bin:$PATH" HOME="$tb_home" XDG_CONFIG_HOME="$tb_home/.config" \
    XDG_RUNTIME_DIR="$tb_run" HYPRLAND_INSTANCE_SIGNATURE=test TB_LOG="$tb_log" \
    PYTHONDONTWRITEBYTECODE=1 "$real_py" - "$repo/desktops/shared/hypr" <<'PY' || return 1
import importlib.machinery
import importlib.util
import os
import sys

hypr = sys.argv[1]
def load(name):
    path = os.path.join(hypr, name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_")[:-3] + "_test", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod

sw = load("settings-window.py")
search = load("settings_search.py")
entry = search.resolve(search.build_index(sw), "windows/title-bars")
assert entry and entry["page"] == "windows" and entry["widget"] == "title-bars", entry
assert sw.page_for_id("windows") == "windows"
assert sw.EMBEDDED["windows"][:2] == ("windows-settings.py", "WindowsSettings")

windows = load("windows-settings.py")
assert [c[0] for c in windows.TITLE_BAR_CHOICES] == ["floating", "tiling", "both", "never"]
assert windows.read_settings()["title_bars"] == "never"

class Page:
    def set_status(self, message, error=False):
        assert not error, message

panel = windows.WindowsSettings.__new__(windows.WindowsSettings)
panel.win = Page()
panel.loading = False
panel.state = windows.read_settings()
panel.reload = lambda: setattr(panel, "state", windows.read_settings())
panel.on_pick(None, "title-bars", "both")
assert panel.state["title_bars"] == "both", panel.state
PY
  [[ $(run_tb current) == both && $(cat "$tb_home/.config/demiarch/hyprbars") == both ]] \
    && grep -qx "hyprctl reload" "$tb_log"
}
redirect_tb() {
  run_tb >/dev/null && run_tb --anchor northwest >/dev/null && run_tb menu --corner southwest >/dev/null
}
check "titlebars.sh opens Title bars on the Settings Windows page, lists four options, and saves the choice" tb_settings_window_works

# ── 3. Settings Hub integration (anchor + handoff + profile links) ──────────────────────
profiles_link_titlebars() {
  grep -q "shared/hypr/titlebars.sh:hypr/titlebars.sh" "$repo/desktops/floating/profile.conf"     && grep -q "shared/hypr/titlebars.sh:hypr/titlebars.sh" "$repo/desktops/tiling/profile.conf"
}
check "titlebars.sh is linked in both floating and tiling profiles" profiles_link_titlebars

# The standalone Title bars entry in the Settings Hub was replaced by the Windows page (#274),
# which settings.sh launches from its registry entry; Title bars is one of that page's settings.
settings_wires_titlebars() {
  grep -qx "X-demiArch-Action=windows.sh" "$repo/desktops/shared/settings-apps/demiarch-windows.desktop" \
    && grep -q '"Title bars"' "$repo/desktops/shared/hypr/windows-settings.py"
}
check "Settings Hub reaches Title bars through the Windows page" settings_wires_titlebars

# ── 4. Fresh-install default Floating mode without overwriting existing Tiling user ─────
fresh_defaults_floating() {
  local fhome=$work/fresh-home
  mkdir -p "$fhome/.config/hypr" "$fhome/.local/state"
  local out
  out=$(HOME=$fhome XDG_CONFIG_HOME=$fhome/.config XDG_STATE_HOME=$fhome/.local/state     DEMIARCH_ROOT=$repo bash "$repo/tools/mode" status) || return 1
  [[ $out == floating ]] || return 1
  local ehome=$work/existing-home
  mkdir -p "$ehome/.local/state/demiarch"
  printf 'tiling
' > "$ehome/.local/state/demiarch/desktop-mode"
  (
    export DEMIARCH_ROOT=$repo HOME=$ehome XDG_STATE_HOME=$ehome/.local/state
    # shellcheck source=core/lib/common.sh
    source "$repo/lib/common.sh"
    # shellcheck source=core/lib/desktop.sh
    source "$repo/lib/desktop.sh"
    config_home() { printf '%s' "$ehome"; }
    desktop_mode_migrate floating
  ) >/dev/null 2>&1 || return 1
  [[ $(cat "$ehome/.local/state/demiarch/desktop-mode") == tiling ]]
}
check "fresh install defaults to Floating mode and converge does not overwrite existing Tiling choice (#172)"   fresh_defaults_floating

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
