#!/usr/bin/env bash
# Regression tests for #386: Tiling defaults to Hyprland's dwindle layout, and the layout plus
# every layout option of Hyprland 0.57.2 (layout:*, dwindle:*, master:*, scrolling:*; monocle has
# none) can be set in Settings -> Windows and with "windows.sh layout". Saved in
# ~/.config/demiarch/tiling-layout and read by mode-common.lua on every start and reload.
# Mock hyprctl and notify-send. No Hyprland session.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
hypr=$repo/desktops/shared/hypr
common=$hypr/mode-common.lua
windows_sh=$hypr/windows.sh
layout_py=$hypr/tiling-layout.py

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

home=$work/home
cfg=$home/.config/demiarch/tiling-layout
bin=$work/bin
log=$work/hyprctl.log
mkdir -p "$home/.config/demiarch" "$home/.local/state/demiarch" "$bin"
cat > "$bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$W_LOG"
MOCK
cat > "$bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$bin/hyprctl" "$bin/notify-send"

run() {
  env HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
    PATH="$bin:$PATH" W_LOG="$log" HYPRLAND_INSTANCE_SIGNATURE=test "$@"
}
fresh() { rm -f "$cfg"; : > "$log"; }

# ── Defaults ─────────────────────────────────────────────────────────────────────────────
default_is_dwindle() {
  fresh
  [[ $(run python3 "$layout_py" get layout) == dwindle ]] || return 1
  [[ $(run bash "$windows_sh" layout get layout) == dwindle ]] || return 1
  run bash "$windows_sh" status > "$work/st.out"; grep -qx "Layout: dwindle" "$work/st.out" || return 1
  grep -qx 'layout: dwindle' <<< "$(run bash "$windows_sh" get)" || return 1
  [[ ! -e $cfg ]]
}
check "no saved layout: dwindle is the default and nothing is written (no migration to master)" \
  default_is_dwindle

no_master_migration() {
  ! grep -q 'layout = "master"' "$common" && grep -q '^  layout = "dwindle",' "$common" \
    && ! rg -q 'tiling-layout' "$repo/tools/update" "$repo/lib" 2>/dev/null
}
check "mode-common.lua no longer hard-codes master, and updates write no layout choice" \
  no_master_migration

defaults_match_source() {
  local out
  out=$(run python3 "$layout_py" defaults) || return 1
  local want=(
    'layout: dwindle'
    'layout:single_window_aspect_ratio: 4,3'
    'layout:single_window_aspect_ratio_tolerance: 0.1'
    'dwindle:force_split: follow_mouse'
    'dwindle:preserve_split: false'
    'dwindle:smart_split: false'
    'dwindle:smart_resizing: true'
    'dwindle:permanent_direction_override: false'
    'dwindle:split_width_multiplier: 1'
    'dwindle:use_active_for_splits: true'
    'dwindle:default_split_ratio: 1'
    'dwindle:split_bias: directional'
    'dwindle:precise_mouse_move: false'
    'master:allow_small_split: true'
    'master:mfact: 0.4'
    'master:new_status: slave'
    'master:new_on_top: false'
    'master:new_on_active: none'
    'master:orientation: center'
    'master:slave_count_for_center_master: 3'
    'master:center_master_fallback: left'
    'master:center_ignores_reserved: false'
    'master:smart_resizing: true'
    'master:drop_at_cursor: true'
    'master:always_keep_position: false'
    'master:focus_master_on_close: false'
    'scrolling:fullscreen_on_one_column: true'
    'scrolling:column_width: 0.5'
    'scrolling:focus_fit_method: fit'
    'scrolling:follow_focus: 1'
    'scrolling:follow_min_visible: 0.4'
    'scrolling:explicit_column_widths: 0.333, 0.5, 0.667, 1.0'
    'scrolling:direction: right'
    'scrolling:wrap_focus: true'
    'scrolling:wrap_swapcol: true'
  )
  [[ $out == "$(printf '%s\n' "${want[@]}")" ]] || return 1
  # 2 layout: + 10 dwindle: + 13 master: + 9 scrolling: options, plus the layout line.
  [[ $(grep -c . <<< "$out") == 35 ]]
}
check "defaults list every Hyprland 0.57.2 layout option with demiArch's defaults" defaults_match_source

# ── Layout switching ─────────────────────────────────────────────────────────────────────
switch_all_layouts() {
  local l
  fresh
  for l in master scrolling monocle dwindle; do
    run bash "$windows_sh" layout set layout "$l" >/dev/null || return 1
    [[ $(run python3 "$layout_py" get layout) == "$l" ]] || return 1
    [[ $(run bash "$windows_sh" layout get layout) == "$l" ]] || return 1
  done
  # Back at the default, the file keeps no layout line.
  ! grep -q '^layout=' "$cfg"
}
check "windows.sh layout set switches through master, scrolling, monocle and dwindle" \
  switch_all_layouts

# ── Options ──────────────────────────────────────────────────────────────────────────────
set_get() {
  run bash "$windows_sh" layout set "$1" "$2" >/dev/null || return 1
  [[ $(run bash "$windows_sh" layout get "$1") == "$3" ]]
}

options_round_trip() {
  fresh
  set_get layout:single_window_aspect_ratio 16,9 16,9 || return 1
  set_get layout:single_window_aspect_ratio_tolerance 0.25 0.25 || return 1
  set_get dwindle:force_split 2 right || return 1
  set_get dwindle:force_split left left || return 1
  set_get dwindle:preserve_split yes true || return 1
  set_get dwindle:smart_split on true || return 1
  set_get dwindle:smart_resizing 0 false || return 1
  set_get dwindle:permanent_direction_override true true || return 1
  set_get dwindle:split_width_multiplier 1.5 1.5 || return 1
  set_get dwindle:use_active_for_splits false false || return 1
  set_get dwindle:default_split_ratio 1.2 1.2 || return 1
  set_get dwindle:split_bias current current || return 1
  set_get dwindle:precise_mouse_move true true || return 1
  set_get master:allow_small_split false false || return 1
  set_get master:mfact 0.6 0.6 || return 1
  set_get master:new_status inherit inherit || return 1
  set_get master:new_on_top true true || return 1
  set_get master:new_on_active before before || return 1
  set_get master:orientation top top || return 1
  set_get master:slave_count_for_center_master 4 4 || return 1
  set_get master:center_master_fallback bottom bottom || return 1
  set_get master:center_ignores_reserved true true || return 1
  set_get master:smart_resizing false false || return 1
  set_get master:drop_at_cursor false false || return 1
  set_get master:always_keep_position true true || return 1
  set_get master:focus_master_on_close true true || return 1
  set_get scrolling:fullscreen_on_one_column false false || return 1
  set_get scrolling:column_width 0.7 0.7 || return 1
  set_get scrolling:focus_fit_method center center || return 1
  set_get scrolling:follow_focus 2 2 || return 1
  set_get scrolling:follow_min_visible 0.6 0.6 || return 1
  set_get scrolling:explicit_column_widths '0.25,0.75' '0.25, 0.75' || return 1
  set_get scrolling:direction up up || return 1
  set_get scrolling:wrap_focus false false || return 1
  set_get scrolling:wrap_swapcol false false || return 1
  # Dotted keys are accepted too.
  [[ $(run python3 "$layout_py" get master.mfact) == 0.6 ]] || return 1
  # Every option appears in status.
  [[ $(grep -c . <<< "$(run bash "$windows_sh" layout status)") == 35 ]]
}
check "every layout:, dwindle:, master: and scrolling: option can be set and read back" \
  options_round_trip

reset_one_and_all() {
  run bash "$windows_sh" layout reset master:mfact >/dev/null || return 1
  [[ $(run bash "$windows_sh" layout get master:mfact) == 0.4 ]] || return 1
  [[ $(run bash "$windows_sh" layout get master:orientation) == top ]] || return 1
  run bash "$windows_sh" layout reset >/dev/null || return 1
  [[ $(run bash "$windows_sh" layout status) == "$(run python3 "$layout_py" defaults)" ]]
}
check "reset KEY restores one default, reset restores all defaults" reset_one_and_all

dump_json() {
  fresh
  run bash "$windows_sh" layout set layout scrolling >/dev/null || return 1
  run python3 "$layout_py" dump | python3 -c '
import json, sys
d = json.load(sys.stdin)
assert d["layout"] == "scrolling", d["layout"]
assert d["layouts"] == ["dwindle", "master", "scrolling", "monocle"], d["layouts"]
assert d["default_layout"] == "dwindle"
groups = {}
for o in d["options"]:
    groups[o["group"]] = groups.get(o["group"], 0) + 1
assert groups == {"layout": 2, "dwindle": 10, "master": 13, "scrolling": 9}, groups
'
}
check "dump returns JSON with the 4 layouts and all option groups" dump_json

# ── Invalid input ────────────────────────────────────────────────────────────────────────
rejects() {
  local before after
  before=$(cat "$cfg" 2>/dev/null)
  if run bash "$windows_sh" layout set "$1" "$2" >/dev/null 2>"$work/err"; then return 1; fi
  grep -q '^tiling-layout: ' "$work/err" || return 1
  ! grep -qi traceback "$work/err" || return 1
  after=$(cat "$cfg" 2>/dev/null)
  [[ $before == "$after" ]]
}

invalid_rejected() {
  fresh
  run bash "$windows_sh" layout set layout master >/dev/null || return 1
  rejects layout spiral || return 1
  rejects layout lua:custom || return 1
  rejects dwindle:no_such_option true || return 1
  rejects monocle:anything true || return 1
  rejects master:mfact 1.5 || return 1
  rejects master:mfact abc || return 1
  rejects master:orientation diagonal || return 1
  rejects master:new_status middle || return 1
  rejects master:slave_count_for_center_master 11 || return 1
  rejects master:slave_count_for_center_master 2.5 || return 1
  rejects master:allow_small_split maybe || return 1
  rejects dwindle:force_split 3 || return 1
  rejects dwindle:default_split_ratio 0.05 || return 1
  rejects dwindle:split_width_multiplier 3.5 || return 1
  rejects scrolling:column_width 0.05 || return 1
  rejects scrolling:follow_focus 3 || return 1
  rejects scrolling:direction sideways || return 1
  rejects scrolling:explicit_column_widths 'a,b' || return 1
  rejects layout:single_window_aspect_ratio 4 || return 1
  rejects layout:single_window_aspect_ratio 4,2000 || return 1
  rejects layout:single_window_aspect_ratio_tolerance 2 || return 1
  run bash "$windows_sh" layout get bogus:key >/dev/null 2>&1 && return 1
  run bash "$windows_sh" layout reset bogus:key >/dev/null 2>&1 && return 1
  [[ $(run bash "$windows_sh" layout get layout) == master ]]
}
check "invalid layouts, unknown keys and out-of-range values are rejected and change nothing" \
  invalid_rejected

# ── Live reload, dry-run, persistence ────────────────────────────────────────────────────
live_reload() {
  fresh
  run bash "$windows_sh" layout set layout master >/dev/null || return 1
  grep -qx 'hyprctl reload' "$log" || return 1
  : > "$log"
  run bash "$windows_sh" layout set master:mfact 0.5 >/dev/null || return 1
  grep -qx 'hyprctl reload' "$log" || return 1
  : > "$log"
  run bash "$windows_sh" layout reset >/dev/null || return 1
  grep -qx 'hyprctl reload' "$log" || return 1
  : > "$log"
  run bash "$windows_sh" layout set master:mfact 9 >/dev/null 2>&1
  ! grep -q hyprctl "$log"
}
check "set and reset reload Hyprland; a rejected value does not" live_reload

dry_run() {
  local out
  fresh
  out=$(run bash "$windows_sh" --dry-run layout set layout master) || return 1
  [[ $out == 'dry-run: would set layout from dwindle to master and reload Hyprland' ]] || return 1
  out=$(run bash "$windows_sh" layout set layout master --dry-run) || return 1
  [[ $out == 'dry-run: would set layout from dwindle to master and reload Hyprland' ]] || return 1
  [[ ! -e $cfg ]] && ! grep -q hyprctl "$log"
}
check "--dry-run reports the change and writes and reloads nothing" dry_run

persists() {
  fresh
  run bash "$windows_sh" layout set layout scrolling >/dev/null || return 1
  run bash "$windows_sh" layout set scrolling:column_width 0.8 >/dev/null || return 1
  # A new process (as after an update or a new session) reads the same file.
  [[ $(run bash "$windows_sh" layout get layout) == scrolling ]] || return 1
  [[ $(run bash "$windows_sh" layout get scrolling:column_width) == 0.8 ]] || return 1
  grep -qx 'layout=scrolling' "$cfg" && grep -qx 'scrolling:column_width=0.8' "$cfg"
}
check "choices persist in ~/.config/demiarch/tiling-layout across runs" persists

symlink_refused() {
  fresh
  echo keep > "$work/target"
  ln -s "$work/target" "$cfg"
  run bash "$windows_sh" layout set layout master >/dev/null 2>"$work/err" && return 1
  grep -q 'refusing to replace symlink' "$work/err" || return 1
  ! grep -qi traceback "$work/err" || return 1
  [[ $(cat "$work/target") == keep ]] || return 1
  [[ $(run bash "$windows_sh" layout get layout) == dwindle ]] || return 1
  rm -f "$cfg"
  local leftover=0 f
  for f in "$home/.config/demiarch"/.tiling-layout.*; do [[ -e $f ]] && leftover=1; done
  (( leftover == 0 ))
}
check "a symlink at the settings path is refused cleanly on read and write" symlink_refused

# ── Lua: mode-common.lua under a stubbed hl ──────────────────────────────────────────────
cat > "$work/stub.lua" <<'LUA'
local configs = {}
local function rec(t, p)
  for k, v in pairs(t) do
    local key = p == "" and k or p .. "." .. k
    if type(v) == "table" and v[1] == nil then rec(v, key)
    else configs[key] = type(v) == "table" and table.concat(v, ",") or tostring(v) end
  end
end
local noop = function() end
hl = {
  dsp = { focus = noop, exec_cmd = noop, layout = noop, cursor = { move = noop },
    window = { cycle_next = noop, alter_zorder = noop, fullscreen = noop, float = noop,
      swap = noop, move = noop, resize = noop, drag = noop, close = noop } },
  plugin = { hyprbars = { add_button = noop } },
  workspace_rule = noop, window_rule = noop, layer_rule = noop,
  config = function(c) rec(c, "") end,
  get_config = function() return nil end,
  on = noop, bind = noop, dispatch = noop, exec_cmd = noop,
  get_active_window = function() return nil end,
}
dofile(arg[1])
local keys = {}
for k in pairs(configs) do keys[#keys + 1] = k end
table.sort(keys)
for _, k in ipairs(keys) do print(k .. "=" .. configs[k]) end
LUA

lua_config() {
  env -u XDG_CONFIG_HOME HOME="$home" XDG_CONFIG_HOME="$home/.config" \
    XDG_STATE_HOME="$home/.local/state" lua "$work/stub.lua" "$common"
}

lua_default() {
  fresh
  local out
  out=$(lua_config) || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || return 1
  grep -qx 'master.orientation=center' <<< "$out" || return 1
  grep -qx 'master.mfact=0.4' <<< "$out" || return 1
  grep -qx 'master.allow_small_split=true' <<< "$out" || return 1
  grep -qx 'master.slave_count_for_center_master=3' <<< "$out" || return 1
  grep -qx 'layout.single_window_aspect_ratio=4,3' <<< "$out" || return 1
  grep -qx 'dwindle.force_split=0' <<< "$out" || return 1
  grep -qx 'scrolling.direction=right' <<< "$out"
}
check "Lua: with no saved file the config uses dwindle and keeps the centred master defaults" \
  lua_default

lua_saved() {
  fresh
  run bash "$windows_sh" layout set layout master >/dev/null || return 1
  run bash "$windows_sh" layout set master:orientation top >/dev/null || return 1
  run bash "$windows_sh" layout set master:mfact 0.6 >/dev/null || return 1
  run bash "$windows_sh" layout set dwindle:force_split right >/dev/null || return 1
  run bash "$windows_sh" layout set dwindle:preserve_split true >/dev/null || return 1
  run bash "$windows_sh" layout set scrolling:focus_fit_method center >/dev/null || return 1
  run bash "$windows_sh" layout set scrolling:follow_focus 0 >/dev/null || return 1
  run bash "$windows_sh" layout set layout:single_window_aspect_ratio 16,9 >/dev/null || return 1
  local out
  out=$(lua_config) || return 1
  grep -qx 'general.layout=master' <<< "$out" || return 1
  grep -qx 'master.orientation=top' <<< "$out" || return 1
  grep -qx 'master.mfact=0.6' <<< "$out" || return 1
  grep -qx 'dwindle.force_split=2' <<< "$out" || return 1
  grep -qx 'dwindle.preserve_split=true' <<< "$out" || return 1
  grep -qx 'scrolling.focus_fit_method=0' <<< "$out" || return 1
  grep -qx 'scrolling.follow_focus=0' <<< "$out" || return 1
  grep -qx 'layout.single_window_aspect_ratio=16,9' <<< "$out" || return 1
  for l in scrolling monocle dwindle; do
    run bash "$windows_sh" layout set layout "$l" >/dev/null || return 1
    grep -qx "general.layout=$l" <<< "$(lua_config)" || return 1
  done
}
check "Lua: a saved layout and saved options are applied on load" lua_saved

lua_corrupt() {
  fresh
  cat > "$cfg" <<'EOF'
layout=spiral
master:orientation=diagonal
master:mfact=7
master:slave_count_for_center_master=lots
dwindle:force_split=9
scrolling:follow_focus=4
layout:single_window_aspect_ratio=oops
unknown:key=1
this line is garbage
EOF
  local out
  out=$(lua_config) || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || return 1
  grep -qx 'master.orientation=center' <<< "$out" || return 1
  grep -qx 'master.mfact=0.4' <<< "$out" || return 1
  grep -qx 'master.slave_count_for_center_master=3' <<< "$out" || return 1
  grep -qx 'dwindle.force_split=0' <<< "$out" || return 1
  grep -qx 'scrolling.follow_focus=1' <<< "$out" || return 1
  grep -qx 'layout.single_window_aspect_ratio=4,3' <<< "$out" || return 1
  # The CLI ignores the same bad entries.
  [[ $(run bash "$windows_sh" layout status) == "$(run python3 "$layout_py" defaults)" ]]
}
check "Lua and CLI: corrupt or unknown entries fall back to the defaults" lua_corrupt

# ── Profiles and the GTK3 window ─────────────────────────────────────────────────────────
profiles_link() {
  local p
  for p in floating tiling; do
    grep -q 'shared/hypr/tiling-layout.py:hypr/tiling-layout.py' "$repo/desktops/$p/profile.conf" \
      || return 1
  done
  [[ -x $layout_py ]]
}
check "tiling-layout.py is executable and linked in the floating and tiling profiles" profiles_link

if command -v xvfb-run >/dev/null && python3 -c 'import gi' 2>/dev/null; then
  fresh
  cat > "$work/gtk.py" <<EOF
import importlib.util, os, sys
H = "$hypr"
sys.path.insert(0, H)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
dg.init()
spec = importlib.util.spec_from_file_location("ws", os.path.join(H, "windows-settings.py"))
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)
wa = wm.WindowsSettings(dg, Gtk)
assert isinstance(wa.win, dg.SettingsWindow)
assert wm.read_layout()["layout"] == "dwindle"
assert "dwindle:preserve_split" in wa.option_widgets
# UI proximity: the layout card starts with a drop-down, not the radio grid the card above ends with.
assert isinstance(wa.layout_combo, Gtk.ComboBoxText)
wa.layout_combo.set_active_id("master")
assert wm.read_layout()["layout"] == "master"
assert "master:orientation" in wa.option_widgets and "dwindle:preserve_split" not in wa.option_widgets
kind, w = wa.option_widgets["master:orientation"]
w.set_active_id("top")
kind, w = wa.option_widgets["master:new_on_top"]
w.set_active(True)
kind, w = wa.option_widgets["master:mfact"]
w.set_text("0.6"); w.emit("activate")
kind, w = wa.option_widgets["master:mfact"]
w.set_text("7"); w.emit("activate")
vals = {o["key"]: o["value"] for o in wm.read_layout()["options"]}
assert vals["master:orientation"] == "top", vals
assert vals["master:new_on_top"] == "true", vals
assert vals["master:mfact"] == "0.6", vals
assert "invalid" in wa.win.status.get_text(), wa.win.status.get_text()
wa.layout_combo.set_active_id("scrolling")
assert "scrolling:column_width" in wa.option_widgets
wa.layout_combo.set_active_id("monocle")
assert set(wa.option_widgets) == {"layout:single_window_aspect_ratio",
                                  "layout:single_window_aspect_ratio_tolerance"}
wa.on_reset()
assert wm.read_layout()["layout"] == "dwindle"
vals = {o["key"]: o["value"] for o in wm.read_layout()["options"]}
assert vals["master:orientation"] == "center" and vals["master:mfact"] == "0.4"
wa.win.destroy()
print("GTK_OK")
EOF
  gtk_ui() {
    local out
    out=$(run xvfb-run -a python3 "$work/gtk.py" 2>&1) || { printf '%s\n' "$out"; return 1; }
    grep -qx GTK_OK <<< "$out" && grep -qx 'hyprctl reload' "$log"
  }
  check "GTK3 Windows settings: layout drop-down and option controls save, reject and reset" gtk_ui
else
  echo "  SKIP  GTK3 Windows settings (xvfb-run or PyGObject missing)"
fi

directory_path() {
  fresh
  rm -rf "$cfg"
  mkdir -p "$cfg"
  local out
  out=$(lua_config) || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || return 1
  grep -qx 'master.orientation=center' <<< "$out" || return 1
  [[ $(run bash "$windows_sh" layout get layout) == dwindle ]] || return 1
  rm -rf "$cfg"
}
check "a directory at the settings path falls back to defaults without breaking config loading" \
  directory_path

symlink_path_agrees() {
  fresh
  printf 'layout=master\n' > "$work/linked-layout"
  ln -s "$work/linked-layout" "$cfg"
  local out
  out=$(lua_config) || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || return 1
  [[ $(run bash "$windows_sh" layout get layout) == dwindle ]] || return 1
  rm -f "$cfg"
}
check "a symlinked settings file is ignored by both Lua and the CLI" symlink_path_agrees

symlink_parent_agrees() {
  fresh
  local real=$work/real-demiarch
  rm -rf "$real"
  mkdir -p "$real"
  printf 'layout=master\nmaster:mfact=0.8\n' > "$real/tiling-layout"
  rm -rf "$home/.config/demiarch"
  ln -s "$real" "$home/.config/demiarch"
  local out rc=0
  out=$(lua_config) || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || rc=1
  grep -qx 'master.mfact=0.4' <<< "$out" || rc=1
  [[ $(run bash "$windows_sh" layout get layout) == dwindle ]] || rc=1
  run bash "$windows_sh" layout set layout scrolling >/dev/null 2>"$work/err" && rc=1
  grep -q 'refusing to write through symlink' "$work/err" || rc=1
  grep -qi traceback "$work/err" && rc=1
  grep -qx 'layout=master' "$real/tiling-layout" || rc=1
  rm -f "$home/.config/demiarch"
  mkdir -p "$home/.config/demiarch"
  (( rc == 0 ))
}
check "a symlinked ~/.config/demiarch is ignored on read by Lua and the CLI, and refused on write" \
  symlink_parent_agrees

integer_float_text() {
  fresh
  printf 'master:slave_count_for_center_master=3.0\n' > "$cfg"
  local out
  out=$(lua_config) || return 1
  grep -qx 'master.slave_count_for_center_master=3' <<< "$out" || return 1
  lua -e 'local n = math.tointeger(tonumber("3.0")); assert(math.type(n) == "integer")' || return 1
  printf 'master:slave_count_for_center_master=4.0\n' > "$cfg"
  lua_config | grep -qx 'master.slave_count_for_center_master=4' || return 1
  printf 'master:slave_count_for_center_master=4.5\n' > "$cfg"
  lua_config | grep -qx 'master.slave_count_for_center_master=3'
}
check "Lua: a hand-edited integer option written as 3.0 is applied as an integer" integer_float_text

# ── Deprecated special_scale_factor (#442) ────────────────────────────────────────────────
deprecated_removed() {
  local f
  for f in "$common" "$layout_py" "$hypr/hyprland-settings-schema.json"; do
    ! grep -q 'special_scale_factor' "$f" || return 1
  done
  ! run python3 "$layout_py" dump | grep -q 'special_scale_factor' || return 1
  ! lua_config | grep -q 'special_scale_factor'
}
check "#442: dwindle/master special_scale_factor are gone from mode-common.lua, tiling-layout.py and the schema" \
  deprecated_removed

deprecated_rejected() {
  fresh
  rejects dwindle:special_scale_factor 0.8 || return 1
  rejects master:special_scale_factor 0.5 || return 1
  rejects dwindle.special_scale_factor 0.8 || return 1
  run bash "$windows_sh" layout get master:special_scale_factor >/dev/null 2>&1 && return 1
  [[ ! -e $cfg ]]
}
check "#442: setting or getting the removed special_scale_factor options is rejected" \
  deprecated_rejected

deprecated_saved_ignored() {
  fresh
  cat > "$cfg" <<'EOF'
# demiArch tiling layout (#386). Read by mode-common.lua.
layout=master
dwindle:special_scale_factor=0.8
master.special_scale_factor=0.5
master:mfact=0.6
dwindle:preserve_split=true
EOF
  local out rc=0
  out=$(lua_config) || return 1
  grep -q 'special_scale_factor' <<< "$out" && rc=1
  grep -qx 'general.layout=master' <<< "$out" || rc=1
  grep -qx 'master.mfact=0.6' <<< "$out" || rc=1
  grep -qx 'dwindle.preserve_split=true' <<< "$out" || rc=1
  # The CLI loads the old file cleanly and does not list the removed options.
  run bash "$windows_sh" layout status > "$work/st.out" 2>"$work/err" || rc=1
  grep -q 'special_scale_factor' "$work/st.out" "$work/err" && rc=1
  grep -qi traceback "$work/err" && rc=1
  grep -qx 'master:mfact: 0.6' "$work/st.out" || rc=1
  run python3 "$layout_py" dump > "$work/dump.out" 2>"$work/err" || rc=1
  grep -q 'special_scale_factor' "$work/dump.out" && rc=1
  grep -qi traceback "$work/err" && rc=1
  # The next save rewrites the file without the removed keys and keeps the other choices.
  run bash "$windows_sh" layout set master:orientation top >/dev/null 2>"$work/err" || rc=1
  grep -q 'special_scale_factor' "$cfg" && rc=1
  grep -qx 'master:mfact=0.6' "$cfg" || rc=1
  grep -qx 'master:orientation=top' "$cfg" || rc=1
  grep -qx 'layout=master' "$cfg" || rc=1
  grep -q 'special_scale_factor' "$log" && rc=1
  (( rc == 0 ))
}
check "#442: a saved tiling-layout with special_scale_factor loads cleanly, is never applied, and is dropped on the next save" \
  deprecated_saved_ignored

leftovers() { ! grep -q "$work" <<< "$(pgrep -af xvfb | grep -v pgrep || true)"; }
check "no leftover xvfb processes from this test" leftovers

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
